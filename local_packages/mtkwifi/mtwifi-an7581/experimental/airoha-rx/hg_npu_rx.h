/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_RX_H
#define HG_NPU_RX_H

#include <linux/device.h>
#include <linux/dma-mapping.h>
#include <linux/skbuff.h>
#include "hg_npu_rx_wire.h"

struct hg_npu_rx;

/* Same 24-byte host-adapter layout as Airoha/mt76 RX, with explicit endian
 * types and no firmware-supplied skb pointer accepted by this implementation. */
struct hg_npu_rx_desc {
	__le32 ctrl, info, data, addr;
	__le64 reserved;
} __packed;

struct hg_npu_rx_layout {
	dma_addr_t descriptors;
	u32 count, capacity;
};

struct hg_npu_rx_stats {
	u64 packets, bytes, malformed, allocation_drops;
};

/* Both callbacks run in atomic context. receive takes ownership of skb.
 * consumed must publish the consumer index without sleeping or reentry. */
struct hg_npu_rx_callbacks {
	void (*receive)(void *priv, struct sk_buff *skb, u32 info, u32 data);
	void (*consumed)(void *priv, u32 tail);
};

struct hg_npu_rx *hg_npu_rx_alloc(struct device *dma_dev, u32 count, u32 capacity,
	const struct hg_npu_rx_callbacks *callbacks, void *priv);
void hg_npu_rx_get_layout(struct hg_npu_rx *rx, struct hg_npu_rx_layout *layout);
int hg_npu_rx_mark_live(struct hg_npu_rx *rx);
/* Caller must first stop producer DMA and disable/synchronize IRQ and polling.
 * An uncertain firmware acknowledgement is NOT sufficient to free memory.
 * A started ring is single-use: mark_live returns -EBUSY after quiescence.
 * Allocate a fresh layout for another DMA epoch; stale DONE/indices/scatter
 * state must not be reused, even if the previous ring appears empty. */
void hg_npu_rx_mark_quiesced(struct hg_npu_rx *rx);
int hg_npu_rx_poll(struct hg_npu_rx *rx, int budget);
/* Non-consuming recheck for NAPI rearm: false for incomplete fragment chains.
 * Same process/softirq and serialized-lifecycle requirements as poll. */
bool hg_npu_rx_ready(struct hg_npu_rx *rx);
void hg_npu_rx_get_stats(struct hg_npu_rx *rx, struct hg_npu_rx_stats *stats);
/* Refuses while live. Never forcibly frees buffers visible to the producer. */
int hg_npu_rx_free(struct hg_npu_rx *rx);

#endif
