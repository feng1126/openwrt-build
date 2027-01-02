// SPDX-License-Identifier: GPL-2.0-only
/* Experimental Airoha RX host transport. It does not program NPU/WFDMA.
 * A separate, verified firmware/ring owner must publish and quiesce queues.
 * Inspired by mt76 npu.c and the public MT7916 SDK host-adapter wire layout.
 */
#include <linux/err.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include "hg_npu_rx.h"

struct hg_npu_rx_slot {
	void *buffer;
	dma_addr_t dma;
};

struct hg_npu_rx {
	struct device *dev;
	struct hg_npu_rx_desc *desc;
	dma_addr_t desc_dma;
	struct hg_npu_rx_slot *slots;
	struct hg_npu_rx_callbacks callbacks;
	void *priv;
	u32 count, capacity, tail;
	bool live, started;
	bool discarding;
	spinlock_t lock;
	struct hg_npu_rx_stats stats;
};

static_assert(sizeof(struct hg_npu_rx_desc) == 24);

/* Coherent allocations avoid exporting arbitrary physical addresses and avoid
 * reusing a streaming mapping after its skb is handed to the network stack.
 * This first transport deliberately copies the bounded completed frame. */
struct hg_npu_rx *hg_npu_rx_alloc(struct device *dev, u32 count, u32 capacity,
	const struct hg_npu_rx_callbacks *callbacks, void *priv)
{
	struct hg_npu_rx *rx;
	u32 i;
	int err = -ENOMEM;

	if (!dev || !callbacks || !callbacks->receive || !callbacks->consumed ||
	    count < HG_NPU_RX_MAX_FRAGS || count > 1024 ||
	    capacity < 64 || capacity > 0x3fff)
		return ERR_PTR(-EINVAL);
	rx = kzalloc(sizeof(*rx), GFP_KERNEL);
	if (!rx)
		return ERR_PTR(-ENOMEM);
	rx->dev = get_device(dev);
	rx->count = count;
	rx->capacity = capacity;
	rx->callbacks = *callbacks;
	rx->priv = priv;
	spin_lock_init(&rx->lock);
	rx->slots = kcalloc(count, sizeof(*rx->slots), GFP_KERNEL);
	if (!rx->slots)
		goto fail;
	rx->desc = dma_alloc_coherent(dev, count * sizeof(*rx->desc),
				      &rx->desc_dma, GFP_KERNEL);
	if (!rx->desc)
		goto fail;
	if (upper_32_bits(rx->desc_dma) ||
	    upper_32_bits(rx->desc_dma + count * sizeof(*rx->desc) - 1)) {
		err = -ERANGE;
		goto fail;
	}
	memset(rx->desc, 0, count * sizeof(*rx->desc));
	for (i = 0; i < count; i++) {
		struct hg_npu_rx_slot *slot = &rx->slots[i];

		slot->buffer = dma_alloc_coherent(dev, capacity, &slot->dma, GFP_KERNEL);
		if (!slot->buffer)
			goto fail;
		if (upper_32_bits(slot->dma) || upper_32_bits(slot->dma + capacity - 1)) {
			err = -ERANGE;
			goto fail;
		}
		rx->desc[i].addr = cpu_to_le32(lower_32_bits(slot->dma));
		rx->desc[i].ctrl = cpu_to_le32(capacity << 15);
	}
	dma_wmb();
	return rx;
fail:
	hg_npu_rx_free(rx);
	return ERR_PTR(err);
}
EXPORT_SYMBOL_GPL(hg_npu_rx_alloc);

void hg_npu_rx_get_layout(struct hg_npu_rx *rx, struct hg_npu_rx_layout *layout)
{
	layout->descriptors = rx->desc_dma;
	layout->count = rx->count;
	layout->capacity = rx->capacity;
}
EXPORT_SYMBOL_GPL(hg_npu_rx_get_layout);

int hg_npu_rx_mark_live(struct hg_npu_rx *rx)
{
	int ret = 0;

	spin_lock_bh(&rx->lock);
	if (rx->live)
		ret = -EALREADY;
	/* Quiescence does not reset indices, pending DONE or scatter state.
	 * Reusing this layout would expose packets from the previous DMA epoch. */
	else if (rx->started)
		ret = -EBUSY;
	else if (!try_module_get(THIS_MODULE))
		ret = -ENODEV;
	else {
		dma_wmb();
		rx->live = true;
		rx->started = true;
	}
	spin_unlock_bh(&rx->lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_rx_mark_live);

void hg_npu_rx_mark_quiesced(struct hg_npu_rx *rx)
{
	bool was_live;

	spin_lock_bh(&rx->lock);
	was_live = rx->live;
	rx->live = false;
	spin_unlock_bh(&rx->lock);
	if (was_live)
		module_put(THIS_MODULE);
}
EXPORT_SYMBOL_GPL(hg_npu_rx_mark_quiesced);

/* Called with rx->lock held; only producer-completed descriptors are decoded. */
static int hg_npu_rx_peek(struct hg_npu_rx *rx, unsigned int *ctrl,
	unsigned int *infos, struct hg_npu_rx_view *view)
{
	u32 i, index;

	for (i = 0; i < HG_NPU_RX_MAX_FRAGS; i++) {
		index = (rx->tail + i) % rx->count;
		ctrl[i] = le32_to_cpu(READ_ONCE(rx->desc[index].ctrl));
	}
	dma_rmb();
	for (i = 0; i < HG_NPU_RX_MAX_FRAGS; i++) {
		index = (rx->tail + i) % rx->count;
		infos[i] = (ctrl[i] & HG_NPU_RX_DONE) ?
			le32_to_cpu(READ_ONCE(rx->desc[index].info)) : 0;
	}
	return hg_npu_rx_inspect(ctrl, infos, HG_NPU_RX_MAX_FRAGS, rx->capacity, view);
}

bool hg_npu_rx_ready(struct hg_npu_rx *rx)
{
	unsigned int ctrl[HG_NPU_RX_MAX_FRAGS], infos[HG_NPU_RX_MAX_FRAGS];
	struct hg_npu_rx_view view;
	bool ready;

	spin_lock_bh(&rx->lock);
	ready = rx->live && hg_npu_rx_peek(rx, ctrl, infos, &view) != -EAGAIN;
	spin_unlock_bh(&rx->lock);
	return ready;
}
EXPORT_SYMBOL_GPL(hg_npu_rx_ready);

int hg_npu_rx_poll(struct hg_npu_rx *rx, int budget)
{
	int work = 0;

	/* Caller serializes NAPI/poll and disables it before mark_quiesced/free. */
	while (work < budget) {
		unsigned int ctrl[HG_NPU_RX_MAX_FRAGS], infos[HG_NPU_RX_MAX_FRAGS];
		struct hg_npu_rx_view view;
		struct sk_buff *skb = NULL;
		u32 info = 0, data = 0, index, i;
		int ret;

		spin_lock_bh(&rx->lock);
		if (!rx->live) {
			spin_unlock_bh(&rx->lock);
			break;
		}
		/* Ownership is published by the producer's DONE bit. Read ctrl
		 * before the acquire barrier; payload/info are read only afterward. */
		ret = hg_npu_rx_peek(rx, ctrl, infos, &view);
		if (ret == -EAGAIN) {
			spin_unlock_bh(&rx->lock);
			break;
		}
		dma_rmb();
		if (!ret && !rx->discarding && view.length >= 24) {
			skb = alloc_skb(view.length, GFP_ATOMIC);
			if (skb) {
				info = le32_to_cpu(READ_ONCE(rx->desc[rx->tail].info));
				data = le32_to_cpu(READ_ONCE(rx->desc[rx->tail].data));
				for (i = 0; i < view.fragments; i++) {
					u32 len = (ctrl[i] >> 1) & 0x3fff;

					index = (rx->tail + i) % rx->count;
					skb_put_data(skb, rx->slots[index].buffer, len);
				}
				rx->stats.packets++;
				rx->stats.bytes += view.length;
			} else
				rx->stats.allocation_drops++;
		} else
			rx->stats.malformed++;
		/* A malformed/scattered chain must not be mistaken for a fresh
		 * RMAC packet at the following descriptor. Drain through LAST. */
		rx->discarding = (ret || rx->discarding) &&
			!(ctrl[view.fragments - 1] & HG_NPU_RX_LAST) &&
			((ctrl[view.fragments - 1] >> 15) & 0x3fff) !=
			((ctrl[view.fragments - 1] >> 1) & 0x3fff);
		/* Reset all descriptors before publishing any DONE=0 ownership.
		 * Buffer addresses always come from our allocation table. */
		for (i = 0; i < view.fragments; i++) {
			index = (rx->tail + i) % rx->count;
			rx->desc[index].info = 0;
			rx->desc[index].data = 0;
			rx->desc[index].reserved = 0;
			rx->desc[index].addr = cpu_to_le32(lower_32_bits(rx->slots[index].dma));
		}
		dma_wmb();
		for (i = 0; i < view.fragments; i++) {
			index = (rx->tail + i) % rx->count;
			WRITE_ONCE(rx->desc[index].ctrl, cpu_to_le32(rx->capacity << 15));
		}
		dma_wmb();
		rx->tail = (rx->tail + view.fragments) % rx->count;
		rx->callbacks.consumed(rx->priv, rx->tail);
		spin_unlock_bh(&rx->lock);
		if (skb)
			rx->callbacks.receive(rx->priv, skb, info, data);
		work++;
	}
	return work;
}
EXPORT_SYMBOL_GPL(hg_npu_rx_poll);

void hg_npu_rx_get_stats(struct hg_npu_rx *rx, struct hg_npu_rx_stats *stats)
{
	spin_lock_bh(&rx->lock);
	*stats = rx->stats;
	spin_unlock_bh(&rx->lock);
}
EXPORT_SYMBOL_GPL(hg_npu_rx_get_stats);

int hg_npu_rx_free(struct hg_npu_rx *rx)
{
	u32 i;

	if (!rx)
		return 0;
	if (READ_ONCE(rx->live))
		return -EBUSY;
	if (rx->slots) {
		for (i = 0; i < rx->count; i++)
			if (rx->slots[i].buffer)
				dma_free_coherent(rx->dev, rx->capacity,
					rx->slots[i].buffer, rx->slots[i].dma);
		kfree(rx->slots);
	}
	if (rx->desc)
		dma_free_coherent(rx->dev, rx->count * sizeof(*rx->desc),
			rx->desc, rx->desc_dma);
	put_device(rx->dev);
	kfree(rx);
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_rx_free);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Experimental HG MTWiFi Airoha RX/TX host transport (no DMA handoff)");
