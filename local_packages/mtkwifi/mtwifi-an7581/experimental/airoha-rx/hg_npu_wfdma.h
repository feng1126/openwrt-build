/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_WFDMA_H
#define HG_NPU_WFDMA_H
#include <linux/io.h>
#include <linux/dma-mapping.h>
#include "hg_npu_fw.h"

/* Offsets MUST come from the chosen MT7916 HIF's actual ring/chip layout.
 * BAR mappings and driver software ownership are held by the vendor adapter.
 * Lifecycle calls require its process-context lifecycle lock and synchronized
 * host RX polling/IRQs. Never infer a hardware band from merged ring indices.
 */
struct hg_npu_wfdma {
	void __iomem *bar;
	u32 bar_size, glo_cfg, irq_mask, rx_ring, rx_irq_bit;
	u32 saved_base, saved_count, saved_cpu, npu_base, npu_count;
	bool published;
};

/* Cold/fresh 1536-entry RX rings only (matched legacy firmware geometry):
 * DMA must already be disabled/idle, the selected
 * host RX IRQ masked and DMA index reset to zero. Programs BASE/COUNT/CPU,
 * checks readback, and NEVER writes a read-only DMA index. Publication is
 * sticky even on error so a partially published DMA layout stays allocated.
 */
int hg_npu_wfdma_take_rx(struct hg_npu_wfdma *w, struct hg_npu_fw *fw,
	dma_addr_t descriptors, u32 count);
/* Disable both WFDMA directions, flush posted writes and poll BUSY boundedly.
 * This alone does not stop firmware/TDMA/PPE or synchronize host callbacks.
 */
int hg_npu_wfdma_stop(struct hg_npu_wfdma *w);
/* Requires this epoch's firmware worker ACKs plus idle/disabled WFDMA. The
 * vendor reset path must reset DMA indices first; no live-ring handback.
 * Caller then restores the vendor software indices before enabling PCI RX.
 */
int hg_npu_wfdma_restore_rx(struct hg_npu_wfdma *w, struct hg_npu_fw *fw);
#endif
