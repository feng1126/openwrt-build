// SPDX-License-Identifier: GPL-2.0-only
/* NAPI/IRQ integration for the MT7916 legacy host queues. No auto-probe/start.
 * Register roles are cross-checked against the SDK and Airoha kernel driver;
 * their CPU/DMA names differ, so use producer/consumer roles below.
 */
#include <linux/err.h>
#include <linux/interrupt.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/netdevice.h>
#include <linux/pci.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/workqueue.h>
#include <linux/soc/airoha/airoha_offload.h>
#include "hg_npu_backend.h"

#define HG_NPU_WLAN_BASE 0x30d000
#define HG_NPU_IRQ_STATUS (HG_NPU_WLAN_BASE + 0x30)
#define HG_NPU_IRQ_MASK(band) (HG_NPU_WLAN_BASE + 0x34 + 4 * (band))
#define HG_NPU_IRQ_BIT(band) (1U << (16 + (band)))
#define HG_NPU_RX_REG(band) (HG_NPU_WLAN_BASE + 0x180 + 16 * (band))
#define HG_NPU_TX_REG(band) (HG_NPU_WLAN_BASE + 0xa0 + 16 * (band))
#define HG_NPU_PRODUCER 0x08
#define HG_NPU_CONSUMER 0x0c
#define HG_NPU_TX_REAP_BUDGET 64

struct hg_npu_backend {
	struct regmap *registers;
	struct net_device *napi_dev;
	struct napi_struct napi;
	struct delayed_work tx_work;
	struct hg_npu_rx *rx;
	struct hg_npu_tx *tx;
	struct airoha_npu *owned_npu;
	struct airoha_ppe_dev *owned_ppe;
	struct hg_npu_backend_callbacks callbacks;
	void *priv;
	u32 band;
	int irq, io_error;
	u32 route_refs;
	bool armed, running, paused, quiesced;
	/* IRQ/NAPI rearm share irq_lock; no queue locks may be taken under it.
	 * submit_lock gates TX against pause; order: submit -> TX -> IRQ. */
	spinlock_t irq_lock, submit_lock;
};

/* irq_lock held. Preserve first failure; mask just our event, never free DMA. */
static void hg_npu_backend_fail(struct hg_npu_backend *b, int error)
{
	if (!b->io_error) {
		b->io_error = error;
		regmap_update_bits(b->registers, HG_NPU_IRQ_MASK(b->band),
			HG_NPU_IRQ_BIT(b->band), 0);
	}
}

static int hg_npu_backend_write(struct hg_npu_backend *b, u32 reg, u32 value)
{
	unsigned long flags;
	int ret;

	spin_lock_irqsave(&b->irq_lock, flags);
	ret = b->io_error;
	if (!ret) {
		ret = regmap_write(b->registers, reg, value);
		if (ret)
			hg_npu_backend_fail(b, ret);
	}
	spin_unlock_irqrestore(&b->irq_lock, flags);
	return ret;
}

static void hg_npu_backend_receive(void *priv, struct sk_buff *skb, u32 info, u32 data)
{
	struct hg_npu_backend *b = priv;

	b->callbacks.receive(b->priv, skb, info, data);
}

static void hg_npu_backend_consumed(void *priv, u32 tail)
{
	struct hg_npu_backend *b = priv;

	hg_npu_backend_write(b, HG_NPU_RX_REG(b->band) + HG_NPU_CONSUMER, tail);
}

static void hg_npu_backend_notify(void *priv, u32 head)
{
	struct hg_npu_backend *b = priv;

	/* Ownership has already transferred. MMIO failure must retain the skb. */
	if (!hg_npu_backend_write(b, HG_NPU_TX_REG(b->band) + HG_NPU_PRODUCER, head))
		queue_delayed_work(system_wq, &b->tx_work, msecs_to_jiffies(1));
}

static void hg_npu_backend_schedule(struct hg_npu_backend *b)
{
	unsigned long flags;
	int ret;

	spin_lock_irqsave(&b->irq_lock, flags);
	if (b->running && !b->io_error) {
		ret = regmap_update_bits(b->registers, HG_NPU_IRQ_MASK(b->band),
			HG_NPU_IRQ_BIT(b->band), 0);
		if (ret)
			hg_npu_backend_fail(b, ret);
		else
			napi_schedule(&b->napi);
	}
	spin_unlock_irqrestore(&b->irq_lock, flags);
}

static void hg_npu_backend_tx_work(struct work_struct *work)
{
	struct hg_npu_backend *b = container_of(to_delayed_work(work),
		struct hg_npu_backend, tx_work);

	/* TX completion cannot depend on receiving an unrelated RX interrupt. */
	hg_npu_backend_schedule(b);
}

static irqreturn_t hg_npu_backend_irq(int irq, void *priv)
{
	struct hg_npu_backend *b = priv;
	unsigned long flags;
	u32 status, bit = HG_NPU_IRQ_BIT(b->band);
	irqreturn_t result = IRQ_NONE;
	int ret;

	(void)irq;
	spin_lock_irqsave(&b->irq_lock, flags);
	if (!b->running || b->io_error)
		goto out;
	ret = regmap_read(b->registers, HG_NPU_IRQ_STATUS, &status);
	if (ret) {
		hg_npu_backend_fail(b, ret);
		goto out;
	}
	if (!(status & bit))
		goto out;
	result = IRQ_HANDLED;
	ret = regmap_update_bits(b->registers, HG_NPU_IRQ_MASK(b->band), bit, 0);
	if (!ret)
		/* W1C: never acknowledge the other band's pending status. */
		ret = regmap_write(b->registers, HG_NPU_IRQ_STATUS, bit);
	if (ret)
		hg_npu_backend_fail(b, ret);
	else
		napi_schedule(&b->napi);
out:
	spin_unlock_irqrestore(&b->irq_lock, flags);
	return result;
}

static int hg_npu_backend_poll(struct napi_struct *napi, int budget)
{
	struct hg_npu_backend *b = container_of(napi, struct hg_npu_backend, napi);
	struct hg_npu_tx_stats stats;
	unsigned long flags;
	u32 consumer;
	int ret, work = 0;

	if (!READ_ONCE(b->running) || READ_ONCE(b->io_error))
		goto complete;
	spin_lock_irqsave(&b->irq_lock, flags);
	ret = regmap_read(b->registers,
		HG_NPU_TX_REG(b->band) + HG_NPU_CONSUMER, &consumer);
	if (ret)
		hg_npu_backend_fail(b, ret);
	spin_unlock_irqrestore(&b->irq_lock, flags);
	if (!ret) {
		ret = hg_npu_tx_complete(b->tx, consumer, HG_NPU_TX_REAP_BUDGET);
		if (ret < 0) {
			spin_lock_irqsave(&b->irq_lock, flags);
			hg_npu_backend_fail(b, ret);
			spin_unlock_irqrestore(&b->irq_lock, flags);
		}
	}
	if (!READ_ONCE(b->io_error) && budget > 0)
		work = hg_npu_rx_poll(b->rx, budget);
	if (!READ_ONCE(b->io_error) && READ_ONCE(b->running)) {
		hg_npu_tx_get_stats(b->tx, &stats);
		if (stats.submitted != stats.completed + stats.aborted)
			queue_delayed_work(system_wq, &b->tx_work, msecs_to_jiffies(1));
	}
complete:
	/* A zero-budget invocation may reap TX but must not complete RX NAPI. */
	if (budget > 0 && work < budget && napi_complete_done(napi, work)) {
		spin_lock_irqsave(&b->irq_lock, flags);
		if (b->running && !b->io_error) {
			ret = regmap_update_bits(b->registers, HG_NPU_IRQ_MASK(b->band),
				HG_NPU_IRQ_BIT(b->band), HG_NPU_IRQ_BIT(b->band));
			if (ret)
				hg_npu_backend_fail(b, ret);
		}
		spin_unlock_irqrestore(&b->irq_lock, flags);
		/* Check after unmask without holding irq_lock (RX -> IRQ lock order).
		 * Only complete/malformed chains count; partial chains must not spin. */
		if (READ_ONCE(b->running) && !READ_ONCE(b->io_error) && hg_npu_rx_ready(b->rx))
			hg_npu_backend_schedule(b);
	}
	return work;
}

struct hg_npu_backend *hg_npu_backend_alloc(struct device *dma_dev,
	struct regmap *registers, int irq, u32 band,
	const struct hg_npu_backend_callbacks *callbacks, void *priv)
{
	const struct hg_npu_rx_callbacks rx_callbacks = {
		.receive = hg_npu_backend_receive,
		.consumed = hg_npu_backend_consumed,
	};
	const struct hg_npu_tx_callbacks tx_callbacks = {
		.notify = hg_npu_backend_notify,
	};
	struct hg_npu_backend *b;
	int err;

	if (!dma_dev || !registers || irq < 0 || band > 1 || !callbacks || !callbacks->receive)
		return ERR_PTR(-EINVAL);
	b = kzalloc(sizeof(*b), GFP_KERNEL);
	if (!b)
		return ERR_PTR(-ENOMEM);
	b->registers = registers;
	b->irq = irq;
	b->band = band;
	b->callbacks = *callbacks;
	b->priv = priv;
	spin_lock_init(&b->irq_lock);
	spin_lock_init(&b->submit_lock);
	INIT_DELAYED_WORK(&b->tx_work, hg_npu_backend_tx_work);
	b->rx = hg_npu_rx_alloc(dma_dev, 512, 3500, &rx_callbacks, b);
	if (IS_ERR(b->rx)) {
		err = PTR_ERR(b->rx);
		goto fail;
	}
	b->tx = hg_npu_tx_alloc(dma_dev, 1024, 3500, &tx_callbacks, b);
	if (IS_ERR(b->tx)) {
		err = PTR_ERR(b->tx);
		goto fail_rx;
	}
	b->napi_dev = alloc_netdev_dummy(0);
	if (!b->napi_dev) {
		err = -ENOMEM;
		goto fail_tx;
	}
	netif_napi_add(b->napi_dev, &b->napi, hg_npu_backend_poll);
	return b;
fail_tx:
	hg_npu_tx_free(b->tx);
fail_rx:
	hg_npu_rx_free(b->rx);
fail:
	kfree(b);
	return ERR_PTR(err);
}
EXPORT_SYMBOL_GPL(hg_npu_backend_alloc);

struct hg_npu_backend *hg_npu_backend_attach(struct device *wlan_dev, u32 band,
	const struct hg_npu_backend_callbacks *callbacks, void *priv)
{
#if IS_REACHABLE(CONFIG_NET_AIROHA_NPU) && IS_REACHABLE(CONFIG_NET_AIROHA)
	struct airoha_ppe_dev *ppe;
	struct hg_npu_backend *b;
	struct airoha_npu *npu;
	struct pci_dev *pci;
	int ret;

	if (!wlan_dev || !dev_is_pci(wlan_dev) || band > 1 ||
	    !callbacks || !callbacks->receive)
		return ERR_PTR(-EINVAL);
	pci = to_pci_dev(wlan_dev);
	if (pci->vendor != 0x14c3 || pci->device != 0x7906)
		return ERR_PTR(-EOPNOTSUPP);
	npu = airoha_npu_get(wlan_dev);
	if (IS_ERR_OR_NULL(npu))
		return ERR_PTR(npu ? PTR_ERR(npu) : -EOPNOTSUPP);
	ppe = airoha_ppe_get_dev(wlan_dev);
	if (IS_ERR_OR_NULL(ppe)) {
		ret = ppe ? PTR_ERR(ppe) : -EOPNOTSUPP;
		goto fail_npu;
	}
	if (!npu->dev || !npu->regmap || npu->irqs[band] < 0) {
		ret = -ENODEV;
		goto fail_ppe;
	}
	b = hg_npu_backend_alloc(npu->dev, npu->regmap, npu->irqs[band],
		band, callbacks, priv);
	if (IS_ERR(b)) {
		ret = PTR_ERR(b);
		goto fail_ppe;
	}
	b->owned_npu = npu;
	b->owned_ppe = ppe;
	return b;
fail_ppe:
	airoha_ppe_put_dev(ppe);
fail_npu:
	airoha_npu_put(npu);
	return ERR_PTR(ret);
#else
	(void)wlan_dev;
	(void)band;
	(void)callbacks;
	(void)priv;
	return ERR_PTR(-EOPNOTSUPP);
#endif
}
EXPORT_SYMBOL_GPL(hg_npu_backend_attach);

void hg_npu_backend_get_layout(struct hg_npu_backend *b,
	struct hg_npu_rx_layout *rx, struct hg_npu_tx_layout *tx)
{
	hg_npu_rx_get_layout(b->rx, rx);
	hg_npu_tx_get_layout(b->tx, tx);
}
EXPORT_SYMBOL_GPL(hg_npu_backend_get_layout);

int hg_npu_backend_arm(struct hg_npu_backend *b)
{
	unsigned long flags;
	int ret;

	if (b->armed)
		return -EALREADY;
	spin_lock_irqsave(&b->irq_lock, flags);
	ret = b->io_error;
	if (!ret)
		ret = regmap_update_bits(b->registers, HG_NPU_IRQ_MASK(b->band),
			HG_NPU_IRQ_BIT(b->band), 0);
	if (ret)
		hg_npu_backend_fail(b, ret);
	spin_unlock_irqrestore(&b->irq_lock, flags);
	if (ret)
		return ret;
	if (!try_module_get(THIS_MODULE))
		return -ENODEV;
	ret = request_irq(b->irq, hg_npu_backend_irq, IRQF_SHARED, "hg-mtwifi-npu", b);
	if (ret)
		goto fail_module;
	napi_enable(&b->napi);
	ret = hg_npu_rx_mark_live(b->rx);
	if (ret)
		goto fail_irq;
	ret = hg_npu_tx_mark_live(b->tx);
	if (ret) {
		/* No successful arm/layout publication: hardware cannot own RX yet. */
		hg_npu_rx_mark_quiesced(b->rx);
		goto fail_irq;
	}
	b->armed = true;
	return 0;
fail_irq:
	napi_disable(&b->napi);
	free_irq(b->irq, b);
fail_module:
	module_put(THIS_MODULE);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_arm);

int hg_npu_backend_run(struct hg_npu_backend *b)
{
	unsigned long flags;
	int ret;

	if (!b->armed || b->paused || b->quiesced)
		return -ESHUTDOWN;
	spin_lock_bh(&b->submit_lock);
	spin_lock_irqsave(&b->irq_lock, flags);
	ret = b->io_error;
	if (!ret && b->running)
		ret = -EALREADY;
	if (!ret) {
		b->running = true;
		/* First poll drains packets produced before the interrupt was enabled. */
		napi_schedule(&b->napi);
	}
	spin_unlock_irqrestore(&b->irq_lock, flags);
	spin_unlock_bh(&b->submit_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_run);

int hg_npu_backend_submit(struct hg_npu_backend *b, struct sk_buff *skb,
	const void *metadata, u32 metadata_len)
{
	int ret;

	spin_lock_bh(&b->submit_lock);
	if (!READ_ONCE(b->running))
		ret = -ESHUTDOWN;
	else if (READ_ONCE(b->io_error))
		ret = READ_ONCE(b->io_error);
	else
		ret = hg_npu_tx_submit(b->tx, skb, metadata, metadata_len);
	spin_unlock_bh(&b->submit_lock);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_submit);

int hg_npu_backend_tx_done(struct hg_npu_backend *b, u32 token)
{
	if (!READ_ONCE(b->armed) || READ_ONCE(b->quiesced))
		return -ESHUTDOWN;
	return hg_npu_tx_release_token(b->tx, token);
}
EXPORT_SYMBOL_GPL(hg_npu_backend_tx_done);

bool hg_npu_backend_token_pending(struct hg_npu_backend *b, u32 token)
{
	return hg_npu_tx_token_pending(b->tx, token);
}
EXPORT_SYMBOL_GPL(hg_npu_backend_token_pending);

int hg_npu_backend_host_tx_empty(struct hg_npu_backend *b)
{
	unsigned long flags;
	u32 producer, consumer;
	int ret;

	spin_lock_irqsave(&b->irq_lock, flags);
	ret = b->io_error;
	if (!ret && (!b->armed || b->quiesced))
		ret = -ESHUTDOWN;
	if (!ret)
		ret = regmap_read(b->registers,
			HG_NPU_TX_REG(b->band) + HG_NPU_PRODUCER, &producer);
	if (!ret)
		ret = regmap_read(b->registers,
			HG_NPU_TX_REG(b->band) + HG_NPU_CONSUMER, &consumer);
	if (!ret && (producer >= 1024 || consumer >= 1024))
		ret = -EPROTO;
	if (ret && ret != -ESHUTDOWN)
		hg_npu_backend_fail(b, ret);
	if (!ret)
		ret = producer == consumer;
	spin_unlock_irqrestore(&b->irq_lock, flags);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_host_tx_empty);

int hg_npu_backend_pin_route(struct hg_npu_backend *b)
{
	if (!b || b->quiesced)
		return -ESHUTDOWN;
	if (b->route_refs == ~0U)
		return -EOVERFLOW;
	b->route_refs++;
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_pin_route);

void hg_npu_backend_unpin_route(struct hg_npu_backend *b)
{
	if (b->route_refs)
		b->route_refs--;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_unpin_route);

int hg_npu_backend_pause(struct hg_npu_backend *b)
{
	unsigned long flags;
	int ret;

	if (!b->armed)
		return -EINVAL;
	if (b->paused)
		return -EALREADY;
	spin_lock_bh(&b->submit_lock);
	spin_lock_irqsave(&b->irq_lock, flags);
	b->running = false;
	ret = regmap_update_bits(b->registers, HG_NPU_IRQ_MASK(b->band),
		HG_NPU_IRQ_BIT(b->band), 0);
	if (ret)
		hg_npu_backend_fail(b, ret);
	spin_unlock_irqrestore(&b->irq_lock, flags);
	spin_unlock_bh(&b->submit_lock);
	synchronize_irq(b->irq);
	napi_disable(&b->napi);
	/* napi_disable waits for ownership, not for code after complete_done.
	 * Wait for the poll's rearm/recheck tail before callbacks can be retired. */
	synchronize_net();
	/* Poll/submit may have queued work just before host synchronization. */
	cancel_delayed_work_sync(&b->tx_work);
	b->paused = true;
	return READ_ONCE(b->io_error);
}
EXPORT_SYMBOL_GPL(hg_npu_backend_pause);

int hg_npu_backend_mark_quiesced(struct hg_npu_backend *b)
{
	if (!b->armed || !b->paused)
		return -EINVAL;
	if (b->quiesced)
		return -EALREADY;
	hg_npu_rx_mark_quiesced(b->rx);
	hg_npu_tx_mark_quiesced(b->tx);
	b->quiesced = true;
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_mark_quiesced);

void hg_npu_backend_get_state(struct hg_npu_backend *b, struct hg_npu_backend_state *state)
{
	state->armed = READ_ONCE(b->armed);
	state->running = READ_ONCE(b->running);
	state->paused = READ_ONCE(b->paused);
	state->quiesced = READ_ONCE(b->quiesced);
	state->io_error = READ_ONCE(b->io_error);
	hg_npu_rx_get_stats(b->rx, &state->rx);
	hg_npu_tx_get_stats(b->tx, &state->tx);
}
EXPORT_SYMBOL_GPL(hg_npu_backend_get_state);

int hg_npu_backend_free(struct hg_npu_backend *b)
{
	bool armed;

	if (!b)
		return 0;
	if (b->route_refs)
		return -EBUSY;
	if (b->armed && (!b->paused || !b->quiesced))
		return -EBUSY;
	armed = b->armed;
	if (armed)
		free_irq(b->irq, b);
	netif_napi_del(&b->napi);
	free_netdev(b->napi_dev);
	hg_npu_tx_free(b->tx);
	hg_npu_rx_free(b->rx);
	if (b->owned_ppe)
		airoha_ppe_put_dev(b->owned_ppe);
	if (b->owned_npu)
		airoha_npu_put(b->owned_npu);
	kfree(b);
	if (armed)
		module_put(THIS_MODULE);
	return 0;
}
EXPORT_SYMBOL_GPL(hg_npu_backend_free);
