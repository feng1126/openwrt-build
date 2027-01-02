/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_FW_H
#define HG_NPU_FW_H
#include <linux/soc/airoha/airoha_offload.h>
#include "hg_npu_fw_abi.h"

struct hg_npu_fw {
	struct airoha_npu *npu;
	u32 epoch;
};

/* Process context only. Caller owns the provider reference and serializes
 * this DBDC-wide control plane. Query/configure never publish DMA addresses.
 */
int hg_npu_fw_query(struct airoha_npu *npu, struct hg_npu_fw_status *status);
int hg_npu_fw_configure(struct hg_npu_fw *fw, struct airoha_npu *npu, u32 epoch);
/* Cold, stopped workers only. Vendor must have disabled WFDMA, prepared the
 * selected TX ring and private coherent TXWI pool, excluded NPU token ranges
 * and published the matching 1024-entry host-input ring before this call.
 */
int hg_npu_fw_configure_tx(struct hg_npu_fw *fw, u32 band,
	const struct hg_npu_fw_tx_config *config);
/* Before start, the caller must exclusively own both radio data rings,
 * configure them and publish valid host rings with their module/DMA pins.
 */
int hg_npu_fw_start(struct hg_npu_fw *fw);
/* Success proves only that all three firmware WiFi workers acknowledged this
 * epoch at task boundaries. It does NOT prove radio WFDMA idle or synchronize
 * vendor TX-free/NAPI/IRQ, TDMA or PPE, and must not directly release DMA.
 * Timeout/error retains all published allocations and forbids PCI fallback.
 */
int hg_npu_fw_stop_workers(struct hg_npu_fw *fw);
#endif
