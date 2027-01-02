// SPDX-License-Identifier: GPL-2.0-only
/* MT7916 host-adapter TX transport; no MMIO, firmware activation or PPE path.
 * Private skb/allocation records are authoritative. Descriptor addresses and
 * reserved fields written by firmware are never used for host reclamation.
 */
#include <linux/err.h>
#include <linux/module.h>
#include <linux/netdevice.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include "hg_npu_tx.h"

struct hg_npu_tx_slot {
	void *buffer;
	dma_addr_t dma;
	struct sk_buff *skb;
	u32 token;
	bool host_done, token_done;
};

struct hg_npu_tx {
	struct device *dev;
	struct hg_npu_tx_desc *desc;
	dma_addr_t desc_dma;
	struct hg_npu_tx_slot *slots;
	struct hg_npu_tx_callbacks callbacks;
	void *priv;
	u32 count, capacity, head, tail, pending, outstanding;
	bool live, started;
	spinlock_t lock;
	struct hg_npu_tx_stats stats;
};

static_assert(sizeof(struct hg_npu_tx_desc) == 208);
static_assert(offsetof(struct hg_npu_tx_desc, vendor) == 16);

struct hg_npu_tx *hg_npu_tx_alloc(struct device *dev, u32 count, u32 capacity,
	const struct hg_npu_tx_callbacks *callbacks, void *priv)
{
	struct hg_npu_tx *tx;
	u32 i;
	int err = -ENOMEM;

	if (!dev || !callbacks || !callbacks->notify || count < 8 || count > 1024 ||
	    capacity < 14 || capacity > HG_NPU_TX_MAX_LEN)
		return ERR_PTR(-EINVAL);
	tx = kzalloc(sizeof(*tx), GFP_KERNEL);
	if (!tx)
		return ERR_PTR(-ENOMEM);
	tx->dev = get_device(dev);
	tx->count = count;
	tx->capacity = capacity;
	tx->callbacks = *callbacks;
	tx->priv = priv;
	spin_lock_init(&tx->lock);
	tx->slots = kcalloc(count, sizeof(*tx->slots), GFP_KERNEL);
	if (!tx->slots)
		goto fail;
	tx->desc = dma_alloc_coherent(dev, count * sizeof(*tx->desc),
				      &tx->desc_dma, GFP_KERNEL);
	if (!tx->desc)
		goto fail;
	if (upper_32_bits(tx->desc_dma) ||
	    upper_32_bits(tx->desc_dma + count * sizeof(*tx->desc) - 1)) {
		err = -ERANGE;
		goto fail;
	}
	memset(tx->desc, 0, count * sizeof(*tx->desc));
	for (i = 0; i < count; i++) {
		struct hg_npu_tx_slot *slot = &tx->slots[i];

		slot->buffer = dma_alloc_coherent(dev, capacity, &slot->dma, GFP_KERNEL);
		if (!slot->buffer)
			goto fail;
		if (upper_32_bits(slot->dma) || upper_32_bits(slot->dma + capacity - 1)) {
			err = -ERANGE;
			goto fail;
		}
	}
	return tx;
fail:
	hg_npu_tx_free(tx);
	return ERR_PTR(err);
}
EXPORT_SYMBOL_GPL(hg_npu_tx_alloc);

void hg_npu_tx_get_layout(struct hg_npu_tx *tx, struct hg_npu_tx_layout *layout)
{
	layout->descriptors = tx->desc_dma;
	layout->count = tx->count;
	layout->capacity = tx->capacity;
}
EXPORT_SYMBOL_GPL(hg_npu_tx_get_layout);

int hg_npu_tx_mark_live(struct hg_npu_tx *tx)
{
	int ret = 0;

	spin_lock_bh(&tx->lock);
	if (tx->live)
		ret = -EALREADY;
	/* Ring restart requires a fresh layout/indices, not a stale partial ring. */
	else if (tx->started)
		ret = -EBUSY;
	else if (!try_module_get(THIS_MODULE))
		ret = -ENODEV;
	else {
		dma_wmb();
		tx->live = true;
		tx->started = true;
	}
	spin_unlock_bh(&tx->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_tx_mark_live);

void hg_npu_tx_mark_quiesced(struct hg_npu_tx *tx)
{
	bool was_live;
	u32 i;

	spin_lock_bh(&tx->lock);
	was_live = tx->live;
	tx->live = false;
	/* The caller has proved DMA is stopped. Retain the coherent buffers for
	 * orderly backend teardown, but return every skb still owned by us. */
	for (i = 0; i < tx->count; i++) {
		if (tx->slots[i].skb) {
			dev_kfree_skb_any(tx->slots[i].skb);
			tx->slots[i].skb = NULL;
			tx->stats.aborted++;
		}
	}
	tx->pending = 0;
	tx->outstanding = 0;
	spin_unlock_bh(&tx->lock);
	if (was_live)
		module_put(THIS_MODULE);
}
EXPORT_SYMBOL_GPL(hg_npu_tx_mark_quiesced);

int hg_npu_tx_submit(struct hg_npu_tx *tx, struct sk_buff *skb,
	const void *metadata, u32 metadata_len)
{
	struct hg_npu_tx_slot *slot;
	struct hg_npu_tx_desc *desc;
	const u8 *meta = metadata;
	u32 token, i;
	int ret = 0;

	if (!skb || !metadata || metadata_len != HG_NPU_TX_MT7916_META_LEN ||
	    skb->len < 14 || skb->len > tx->capacity)
		return -EINVAL;
	token = meta[HG_NPU_TX_TOKEN_OFFSET] |
		((u32)meta[HG_NPU_TX_TOKEN_OFFSET + 1] << 8);
	spin_lock_bh(&tx->lock);
	if (!tx->live) {
		ret = -ESHUTDOWN;
		goto out;
	}
	if (tx->pending >= tx->count - HG_NPU_TX_GUARD || tx->slots[tx->head].skb) {
		tx->stats.full++;
		ret = -ENOSPC;
		goto out;
	}
	/* Bounded prototype lookup. The driver must allocate a non-overlapping
	 * token namespace before calling us; never overwrite a live token. */
	for (i = 0; i < tx->count; i++) {
		if (tx->slots[i].skb && tx->slots[i].token == token) {
			ret = -EEXIST;
			goto out;
		}
	}
	slot = &tx->slots[tx->head];
	desc = &tx->desc[tx->head];
	/* Supports non-linear skbs without changing the caller's packet on error. */
	ret = skb_copy_bits(skb, 0, slot->buffer, skb->len);
	if (ret)
		goto out;
	memset(desc, 0, sizeof(*desc));
	memcpy(desc->vendor, metadata, metadata_len);
	desc->addr = cpu_to_le32(lower_32_bits(slot->dma));
	slot->skb = skb;
	slot->token = token;
	slot->host_done = false;
	slot->token_done = false;
	/* SDK bit layout: DONE[0], VND_LEN[17:1], LEN[30:18]. */
	dma_wmb();
	WRITE_ONCE(desc->ctrl, cpu_to_le32(HG_NPU_TX_DONE |
		(metadata_len << 1) | (skb->len << 18)));
	dma_wmb();
	tx->head = (tx->head + 1) % tx->count;
	tx->pending++;
	tx->outstanding++;
	tx->stats.submitted++;
	tx->stats.bytes += skb->len;
	tx->callbacks.notify(tx->priv, tx->head);
out:
	spin_unlock_bh(&tx->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_tx_submit);

/* tx->lock held. Neither a host index nor TX-free alone is enough to reuse a
 * coherent slot: firmware may have fetched the pointer but still be reading it.
 */
static void hg_npu_tx_try_release(struct hg_npu_tx *tx, struct hg_npu_tx_slot *slot)
{
	if (!slot->host_done || !slot->token_done)
		return;
	dev_consume_skb_any(slot->skb);
	slot->skb = NULL;
	tx->outstanding--;
	tx->stats.released++;
}

int hg_npu_tx_complete(struct hg_npu_tx *tx, u32 consumer, int budget)
{
	u32 distance;
	int work = 0;

	if (budget <= 0)
		return -EINVAL;
	spin_lock_bh(&tx->lock);
	if (!tx->live) {
		work = -ESHUTDOWN;
		goto out;
	}
	if (consumer >= tx->count) {
		work = -EPROTO;
		goto invalid;
	}
	distance = (consumer + tx->count - tx->tail) % tx->count;
	if (distance > tx->pending) {
		work = -EPROTO;
		goto invalid;
	}
	dma_rmb();
	while (distance && work < budget) {
		struct hg_npu_tx_slot *slot = &tx->slots[tx->tail];

		/* Firmware-controlled addr/reserved/length are not reclamation inputs. */
		slot->host_done = true;
		hg_npu_tx_try_release(tx, slot);
		memset(&tx->desc[tx->tail], 0, sizeof(*tx->desc));
		tx->tail = (tx->tail + 1) % tx->count;
		tx->pending--;
		tx->stats.completed++;
		work++;
		distance--;
	}
	goto out;
invalid:
	tx->stats.invalid_completions++;
out:
	spin_unlock_bh(&tx->lock);
	return work;
}
EXPORT_SYMBOL_GPL(hg_npu_tx_complete);

bool hg_npu_tx_token_pending(struct hg_npu_tx *tx, u32 token)
{
	u32 i;
	bool pending = false;

	spin_lock_bh(&tx->lock);
	for (i = 0; i < tx->count; i++) {
		if (tx->slots[i].skb && tx->slots[i].token == token) {
			pending = true;
			break;
		}
	}
	spin_unlock_bh(&tx->lock);
	return pending;
}
EXPORT_SYMBOL_GPL(hg_npu_tx_token_pending);

int hg_npu_tx_release_token(struct hg_npu_tx *tx, u32 token)
{
	u32 i;
	int ret = -ENOENT;

	if (token > 0xffff)
		return -EINVAL;
	spin_lock_bh(&tx->lock);
	if (!tx->live) {
		ret = -ESHUTDOWN;
		goto out;
	}
	for (i = 0; i < tx->count; i++) {
		struct hg_npu_tx_slot *slot = &tx->slots[i];

		if (!slot->skb || slot->token != token)
			continue;
		if (!slot->token_done) {
			slot->token_done = true;
			hg_npu_tx_try_release(tx, slot);
			ret = 0;
		}
		break;
	}
out:
	spin_unlock_bh(&tx->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_tx_release_token);

void hg_npu_tx_get_stats(struct hg_npu_tx *tx, struct hg_npu_tx_stats *stats)
{
	spin_lock_bh(&tx->lock);
	*stats = tx->stats;
	stats->outstanding = tx->outstanding;
	spin_unlock_bh(&tx->lock);
}
EXPORT_SYMBOL_GPL(hg_npu_tx_get_stats);

int hg_npu_tx_free(struct hg_npu_tx *tx)
{
	u32 i;

	if (!tx)
		return 0;
	if (READ_ONCE(tx->live))
		return -EBUSY;
	if (tx->slots) {
		for (i = 0; i < tx->count; i++) {
			struct hg_npu_tx_slot *slot = &tx->slots[i];

			if (slot->skb) {
				dev_kfree_skb_any(slot->skb);
				tx->stats.aborted++;
			}
			if (slot->buffer)
				dma_free_coherent(tx->dev, tx->capacity,
					slot->buffer, slot->dma);
		}
		kfree(tx->slots);
	}
	if (tx->desc)
		dma_free_coherent(tx->dev, tx->count * sizeof(*tx->desc),
				tx->desc, tx->desc_dma);
	put_device(tx->dev);
	kfree(tx);
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_tx_free);
