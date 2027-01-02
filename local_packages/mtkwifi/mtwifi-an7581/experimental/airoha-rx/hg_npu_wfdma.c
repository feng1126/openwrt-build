// SPDX-License-Identifier: GPL-2.0-only
#include <linux/delay.h>
#include <linux/errno.h>
#include <linux/module.h>
#include "hg_npu_wfdma.h"

#define HG_DMA_ENABLE 0x05U /* MT7916: TX[0], RX[2]. */
#define HG_DMA_BUSY 0x0aU   /* MT7916: TX[1], RX[3]. */

static int hg_wfdma_valid(struct hg_npu_wfdma *w)
{
	if (!w || !w->bar || w->bar_size < 16 || !w->rx_irq_bit ||
	    (w->rx_irq_bit & (w->rx_irq_bit - 1)) ||
	    ((w->glo_cfg | w->irq_mask | w->rx_ring) & 3) ||
	    w->glo_cfg > w->bar_size - 4 || w->irq_mask > w->bar_size - 4 ||
	    w->rx_ring > w->bar_size - 16)
		return -EINVAL;
	/* A bad caller must not overwrite GLO_CFG or IRQ mask as ring fields. */
	if ((w->glo_cfg >= w->rx_ring && w->glo_cfg < w->rx_ring + 16) ||
	    (w->irq_mask >= w->rx_ring && w->irq_mask < w->rx_ring + 16) ||
	    w->glo_cfg == w->irq_mask)
		return -EINVAL;
	return 0;
}

static int hg_wfdma_workers_stopped(struct hg_npu_fw *fw)
{
	struct hg_npu_fw_status s;
	int ret;

	if (!fw || !fw->npu || !fw->epoch)
		return -EINVAL;
	ret = hg_npu_fw_query(fw->npu, &s);
	if (ret)
		return ret;
	if (s.epoch != fw->epoch)
		return -ESTALE;
	return !s.running && s.stopped_mask == HG_FW_WORKERS ? 0 : -EBUSY;
}

static int hg_wfdma_idle(struct hg_npu_wfdma *w)
{
	u32 value = readl(w->bar + w->glo_cfg);

	if (value == ~0U)
		return -EIO;
	if (value & (HG_DMA_ENABLE | HG_DMA_BUSY))
		return -EBUSY;
	value = readl(w->bar + w->irq_mask);
	if (value == ~0U)
		return -EIO;
	return value & w->rx_irq_bit ? -EBUSY : 0;
}

static int hg_wfdma_write(struct hg_npu_wfdma *w, u32 offset, u32 value)
{
	writel(value, w->bar + offset);
	return readl(w->bar + offset) == value ? 0 : -EIO;
}

int hg_npu_wfdma_take_rx(struct hg_npu_wfdma *w, struct hg_npu_fw *fw,
	dma_addr_t descriptors, u32 count)
{
	u32 old_base, old_count, old_cpu;
	int ret = hg_wfdma_valid(w);

	if (ret)
		return ret;
	if (w->published)
		return -EALREADY;
	if (!descriptors || (descriptors & 15) || upper_32_bits(descriptors) ||
	    count != 1536 || upper_32_bits(descriptors + count * 16 - 1))
		return -EINVAL;
	ret = hg_wfdma_workers_stopped(fw);
	if (ret)
		return ret;
	ret = hg_wfdma_idle(w);
	if (ret)
		return ret;
	old_base = readl(w->bar + w->rx_ring);
	old_count = readl(w->bar + w->rx_ring + 4);
	old_cpu = readl(w->bar + w->rx_ring + 8);
	if (!old_base || (old_base & 15) || old_count != 1536 ||
	    old_cpu != old_count - 1 || readl(w->bar + w->rx_ring + 12))
		return -EBUSY;
	if (old_base == lower_32_bits(descriptors))
		return -EINVAL;
	w->saved_base = old_base;
	w->saved_count = old_count;
	w->saved_cpu = old_cpu;
	w->npu_base = lower_32_bits(descriptors);
	w->npu_count = count;
	/* Ownership is sticky before the first possible hardware publication.
	 * Even a failed readback cannot prove the posted base write was ignored. */
	w->published = true;
	ret = hg_wfdma_write(w, w->rx_ring, w->npu_base);
	if (!ret)
		ret = hg_wfdma_write(w, w->rx_ring + 4, count);
	if (!ret)
		ret = hg_wfdma_write(w, w->rx_ring + 8, count - 1);
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_wfdma_take_rx);

int hg_npu_wfdma_stop(struct hg_npu_wfdma *w)
{
	u32 value;
	int i, ret = hg_wfdma_valid(w);

	if (ret)
		return ret;
	value = readl(w->bar + w->glo_cfg);
	if (value == ~0U)
		return -EIO;
	writel(value & ~HG_DMA_ENABLE, w->bar + w->glo_cfg);
	for (i = 0; i < 20; i++) {
		value = readl(w->bar + w->glo_cfg);
		if (value == ~0U)
			return -EIO;
		if (!(value & (HG_DMA_ENABLE | HG_DMA_BUSY)))
			return 0;
		usleep_range(1000, 1500);
	}
	return -ETIMEDOUT;
}
EXPORT_SYMBOL_GPL(hg_npu_wfdma_stop);

int hg_npu_wfdma_restore_rx(struct hg_npu_wfdma *w, struct hg_npu_fw *fw)
{
	int ret = hg_wfdma_valid(w);

	if (ret)
		return ret;
	if (!w->published)
		return -EINVAL;
	ret = hg_wfdma_workers_stopped(fw);
	if (ret)
		return ret;
	ret = hg_wfdma_idle(w);
	if (ret)
		return ret;
	if (readl(w->bar + w->rx_ring + 12))
		return -EBUSY;
	/* A previous partial publication may have failed any one of the writes;
	 * stopped/idle hardware permits restoring the complete saved triplet. */
	ret = hg_wfdma_write(w, w->rx_ring, w->saved_base);
	if (!ret)
		ret = hg_wfdma_write(w, w->rx_ring + 4, w->saved_count);
	if (!ret)
		ret = hg_wfdma_write(w, w->rx_ring + 8, w->saved_cpu);
	if (!ret)
		w->published = false;
	return ret;
}
EXPORT_SYMBOL_GPL(hg_npu_wfdma_restore_rx);
