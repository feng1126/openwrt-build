/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_ROUTE_H
#define HG_NPU_ROUTE_H
#include "hg_npu_backend.h"
#include "hg_npu_fw.h"

struct hg_npu_route;
struct hg_npu_route_stats {
	u64 submitted, completed, rejected, full;
};

/* MT7916 namespaces remain within its 8192 hardware tokens, split at 4096.
 * The vendor MUST exclude these ranges from both software free-ID queues
 * before publishing the route. Backend/provider/lifecycle calls are serialized.
 */
struct hg_npu_route *hg_npu_route_alloc(struct hg_npu_backend *band0,
	struct hg_npu_backend *band1, u32 first0, u32 first1, u32 count, u32 epoch);
int hg_npu_route_get_range(struct hg_npu_route *route, u32 band, u32 *first, u32 *count);
int hg_npu_route_activate(struct hg_npu_route *route, struct hg_npu_fw *fw);
void hg_npu_route_deactivate(struct hg_npu_route *route);
/* Atomic peer-fence resume, only after a successful activate in this epoch.
 * Caller holds the vendor lifecycle/fence lock; never after firmware reset.
 */
int hg_npu_route_resume(struct hg_npu_route *route);
/* Returns 0 only for a software token; 1 consumes reserved tokens even on
 * unknown/duplicate/stale completion. NEVER fall through on backend ENOENT.
 * Vendor invokes this inside its adapter's RCU read-side critical section.
 */
int hg_npu_route_handle(struct hg_npu_route *route, u32 token);
/* Zero takes skb ownership. Rewrites only the private metadata copy's token.
 * Token reuse waits for both host-consumption and TX-free completion.
 */
int hg_npu_route_submit(struct hg_npu_route *route, u32 band, struct sk_buff *skb,
	const void *metadata, u32 length);
void hg_npu_route_get_stats(struct hg_npu_route *route, struct hg_npu_route_stats *stats);
/* After vendor unpublish + synchronize_rcu + TX-free synchronization, and
 * backends paused/quiesced. Refuses active/armed-but-not-quiesced backends.
 */
int hg_npu_route_free(struct hg_npu_route *route);
#endif
