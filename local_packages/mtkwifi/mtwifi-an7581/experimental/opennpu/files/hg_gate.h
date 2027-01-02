/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_FW_GATE_H
#define HG_FW_GATE_H

/* HG-specific mailbox extension. Never infer this ABI from a version string
 * or from success returned by a legacy SET_WAIT handler. All fields are u32.
 * STOPPED means WiFi software workers stopped; the host must separately stop
 * and drain the radio's WFDMA before freeing radio-owned allocations.
 */
#include "hg_npu_fw_abi.h"

int hg_wifi_radio_frame(unsigned int band, const void *metadata, unsigned int payload, unsigned int length, unsigned int token);
int hg_host_rx_room(unsigned int band, unsigned int segments);
void hg_wifi_transport_fault(void);

struct hg_fw_gate {
	volatile unsigned int run, epoch, ack[4];
};

/* FENCE must order both coherent SRAM and device/host memory accesses.
 * Each worker is the sole writer of its own ack; hart 0 owns run/epoch.
 */
#ifndef HG_FW_FENCE
#define HG_FW_FENCE() __asm__ volatile("fence iorw, iorw" ::: "memory")
#endif

static inline unsigned int hg_fw_stopped(struct hg_fw_gate *g)
{
	unsigned int i, mask = 0;

	HG_FW_FENCE();
	if (g->run || !g->epoch)
		return 0;
	for (i = 1; i <= 3; i++)
		if (g->ack[i] == g->epoch)
			mask |= 1U << i;
	HG_FW_FENCE();
	return mask;
}

/* Call only between complete tasks. Parked workers retain a stable ACK.
 * Before entering any task they clear it and re-read run after a full fence;
 * STOP can never observe an ACK belonging to an active DMA operation. */
static inline int hg_fw_checkpoint(struct hg_fw_gate *g, unsigned int hart)
{
	if (hart < 1 || hart > 3)
		return 0;
	if (!g->run) {
		g->ack[hart] = g->epoch;
		HG_FW_FENCE();
		return 0;
	}
	g->ack[hart] = 0;
	HG_FW_FENCE();
	if (g->run)
		return 1;
	HG_FW_FENCE();
	g->ack[hart] = g->epoch;
	HG_FW_FENCE();
	return 0;
}

static inline int hg_fw_configure(struct hg_fw_gate *g, unsigned int epoch)
{
	if (!epoch || g->run || (g->epoch && hg_fw_stopped(g) != HG_FW_WORKERS) ||
	    epoch <= g->epoch)
		return 0;
	g->epoch = epoch;
	HG_FW_FENCE();
	return 1;
}

static inline int hg_fw_start(struct hg_fw_gate *g)
{
	if (!g->epoch || g->run)
		return 0;
	HG_FW_FENCE();
	g->run = 1;
	HG_FW_FENCE();
	return 1;
}

static inline void hg_fw_stop(struct hg_fw_gate *g)
{
	g->run = 0;
	HG_FW_FENCE();
}
#endif
