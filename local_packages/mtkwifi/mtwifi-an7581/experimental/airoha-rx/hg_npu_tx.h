/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_TX_H
#define HG_NPU_TX_H

#include <linux/device.h>
#include <linux/dma-mapping.h>
#include <linux/skbuff.h>

/* Legacy MT7916 SDK host-adapter TX, not the MT7992 HW-RRO interface. */
#define HG_NPU_TX_VENDOR_SIZE 192
#define HG_NPU_TX_MT7916_META_LEN 76
/* 32-byte TMAC TXD followed by the firmware TXP flags (2) and token (2). */
#define HG_NPU_TX_TOKEN_OFFSET 34
#define HG_NPU_TX_MAX_LEN 8191
#define HG_NPU_TX_GUARD 5
#define HG_NPU_TX_DONE 1U

struct hg_npu_tx_desc {
	__le32 ctrl, addr;
	/* Never share or recover a kernel skb pointer through firmware memory. */
	__le64 reserved;
	u8 vendor[HG_NPU_TX_VENDOR_SIZE];
};

struct hg_npu_tx_layout {
	dma_addr_t descriptors;
	u32 count, capacity;
};

struct hg_npu_tx_stats {
	u64 submitted, bytes, completed, released, aborted, full, invalid_completions;
	u32 outstanding;
};

struct hg_npu_tx;

/* submit/complete/stats use BH locking: process or softirq context only.
 * A hardware IRQ handler must schedule NAPI instead of calling these APIs.
 */
/* notify publishes the next producer index after ownership is transferred.
 * It runs under the queue spinlock in atomic context: no sleep or reentry.
 * A backend must establish a working, non-failing doorbell before mark_live.
 */
struct hg_npu_tx_callbacks {
	void (*notify)(void *priv, u32 producer);
};

struct hg_npu_tx *hg_npu_tx_alloc(struct device *dma_dev, u32 count, u32 capacity,
	const struct hg_npu_tx_callbacks *callbacks, void *priv);
void hg_npu_tx_get_layout(struct hg_npu_tx *tx, struct hg_npu_tx_layout *layout);
int hg_npu_tx_mark_live(struct hg_npu_tx *tx);
/* First stop all producer DMA/host-buffer reads, and synchronize TX callers,
 * IRQ and polling. A mailbox success or merely masking IRQ is insufficient.
 * Aborts all outstanding owned skbs, retaining coherent allocations until free.
 * Allocate a fresh ring for a subsequent hardware start.
 */
void hg_npu_tx_mark_quiesced(struct hg_npu_tx *tx);
/* Zero transfers skb ownership. Every negative result leaves it with caller.
 * Metadata must contain a unique active host token. No caller may keep a
 * token/DMA mapping independently owning/freeing the same skb on success.
 * Metadata must be the 76-byte MT7916 TXWI/TXP supplied by the vendor adapter.
 */
int hg_npu_tx_submit(struct hg_npu_tx *tx, struct sk_buff *skb,
	const void *metadata, u32 metadata_len);
/* consumer is the next unread index, NOT the last completed descriptor.
 * This acknowledges descriptors ONLY. Payload/skb remain pinned until the
 * matching TX-free token event also arrives. Returns descriptors consumed
 * (bounded by budget), or a negative error. Not an over-the-air ACK count.
 */
int hg_npu_tx_complete(struct hg_npu_tx *tx, u32 consumer, int budget);
/* Call only for a validated TX-free event from the matching queue epoch,
 * hardware token namespace and adapter. Host-consumption may arrive later.
 * Rejects unknown/duplicate/out-of-range tokens; not a user enable parameter.
 */
int hg_npu_tx_release_token(struct hg_npu_tx *tx, u32 token);
/* True until BOTH host consumption and TX-free complete (or proven stop).
 * Used by the private token allocator; a TX-free alone must not recycle IDs.
 */
bool hg_npu_tx_token_pending(struct hg_npu_tx *tx, u32 token);
void hg_npu_tx_get_stats(struct hg_npu_tx *tx, struct hg_npu_tx_stats *stats);
/* Refuses while live. After verified quiescence, aborts remaining owned skbs.
 * Backend serializes lifecycle/layout/free against all other API callers.
 */
int hg_npu_tx_free(struct hg_npu_tx *tx);

#endif
