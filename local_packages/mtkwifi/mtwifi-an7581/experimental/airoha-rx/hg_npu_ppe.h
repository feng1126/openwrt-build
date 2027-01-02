/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_PPE_H
#define HG_NPU_PPE_H
#include <linux/device.h>
#include <linux/skbuff.h>
#include "hg_npu_ppe_abi.h"

struct hg_npu_ppe;
struct hg_npu_ppe_stats {
	u64 ingress, bytes, released, full, completions, invalid_completions;
	u32 pending, rx_live, tx_live, firmware_rx, firmware_tx, returned, slow, flags, fault;
	u64 rx_packets[2], rx_bytes[2], tx_packets[2], tx_bytes[2];
	bool firmware_stats_valid;
	int error;
};

struct hg_npu_ppe *hg_npu_ppe_alloc(struct device *device, u32 epoch);
void hg_npu_ppe_get_config(struct hg_npu_ppe *ppe, struct hg_npu_ppe_config *config);
/* mark_live pins all coherent allocations BEFORE SET36 exposes their addresses.
 * gate_ingress(false) keeps real MAC completion posting available for drain.
 * pause synchronizes software only, and does not establish a DMA stop. */
int hg_npu_ppe_mark_live(struct hg_npu_ppe *ppe);
void hg_npu_ppe_gate_ingress(struct hg_npu_ppe *ppe, bool enable);
int hg_npu_ppe_pause(struct hg_npu_ppe *ppe);
int hg_npu_ppe_mark_quiesced(struct hg_npu_ppe *ppe);
int hg_npu_ppe_free(struct hg_npu_ppe *ppe);
/* Takes skb ownership only on zero. Packet already passed vendor RX security
 * and BA checks. Unsupported lengths/marks remain on the normal Linux path. */
int hg_npu_ppe_ingress(struct hg_npu_ppe *ppe, struct sk_buff *skb,
	u32 band, u32 bss, u32 wcid);
/* Always consumes tokens in the reserved PPE ranges, including stale/duplicate
 * events. Never return a reserved token to the vendor software token queues. */
int hg_npu_ppe_tx_done(struct hg_npu_ppe *ppe, u32 token);
int hg_npu_ppe_publish_station(struct hg_npu_ppe *ppe, u32 wcid, u32 band,
	u32 bss, const u8 *address, const void *metadata, u32 overhead);
bool hg_npu_ppe_station_ready(struct hg_npu_ppe *ppe, u32 wcid, u32 band,
	u32 bss, const u8 *address);
void hg_npu_ppe_invalidate_stations(struct hg_npu_ppe *ppe);
/* Atomic peer fence: request prevents new firmware PPE->radio submissions;
 * firmware ACK covers a complete task. Ordinary host TX continues draining. */
u32 hg_npu_ppe_request_fence(struct hg_npu_ppe *ppe);
bool hg_npu_ppe_fence_acked(struct hg_npu_ppe *ppe, u32 request);
void hg_npu_ppe_release_fence(struct hg_npu_ppe *ppe);
void hg_npu_ppe_get_stats(struct hg_npu_ppe *ppe, struct hg_npu_ppe_stats *stats);
int hg_npu_ppe_pending(struct hg_npu_ppe *ppe);
#endif
