/* SPDX-License-Identifier: GPL-2.0-only */
/* Matched AN7581/MT7916 control protocol; not enabled in upstream presets. */
#include "npu/internal.h"
#include "wifi/wifi.h"
#include "wifi/hg_gate.h"

#ifdef HG_MT7916_TRANSPORT
static struct hg_fw_gate hg_gate;
static u32 hg_retired;
static u32 hg_boot_ready;

void hg_wifi_transport_fault(void)
{
	/* Emergency stop request from a WiFi worker. No pools are freed here;
	 * the host health query observes running=0/retired=1 and quarantines. */
	hg_fw_stop(&hg_gate);
	hg_retired = 1;
	HG_FW_FENCE();
}

void hg_wifi_boot_ready(void)
{
	HG_FW_FENCE();
	hg_boot_ready = 1;
	HG_FW_FENCE();
}

void hg_wifi_worker_poll(void)
{
	/* All callers are boundaries between complete tasks, never inside the
	 * bridge DMA wait loop, a BA lock or an outstanding copy operation. */
	while (!hg_fw_checkpoint(&hg_gate, get_hartid()))
		npu_dbg_poll();
}

int hg_wifi_mail_set(u32 *msg, u32 bytes)
{
	if (!hg_boot_ready || bytes != 20 || (msg[0] & 15) || msg[2] != HG_FW_MAGIC ||
	    msg[3] != HG_FW_ABI || !hg_ppe_can_reset() || !hg_fw_configure(&hg_gate, msg[4]))
		return NPU_MBOX_EINVAL;
	hg_retired = 0;
	hg_ppe_reset();
	hg_wifi_tx_reset();
	/* No worker can touch the previous epoch. The host has detached and
	 * stopped its previous radio rings. Start with a complete buffer-ID pool
	 * rather than leaking IDs retained in old forwarding/pipeline queues. */
	buf_mgr_init();
	rxd_2g_init_done = rxd_5g_init_done = 0;
	wifi_pkt_buf_addr = 0;
	return NPU_MBOX_SUCCESS;
}

int hg_wifi_mail_get(u32 *msg, u32 bytes)
{
	u32 i;

	if (bytes != 8 + HG_FW_INFO_WORDS * 4 || (msg[0] & 15))
		return NPU_MBOX_EINVAL;
	for (i = 0; i < HG_FW_INFO_WORDS; i++)
		msg[2 + i] = 0;
	msg[2] = HG_FW_MAGIC;
	msg[3] = HG_FW_ABI;
	msg[4] = HG_FW_CAP_RX | HG_FW_CAP_WORKER_STOP | HG_FW_CAP_TX | HG_FW_CAP_PAGE_POOL;
	if (hg_wifi_tx_ready())
		msg[4] |= HG_FW_CAP_TX_READY;
	if (hg_boot_ready)
		msg[4] |= HG_FW_CAP_BOOT_READY;
	msg[4] |= HG_FW_CAP_PPE;
	if (hg_ppe_ready()) msg[4] |= HG_FW_CAP_PPE_READY;
	msg[5] = hg_gate.epoch;
	msg[6] = hg_gate.run;
	msg[7] = hg_fw_stopped(&hg_gate);
	msg[8] = hg_retired;
	msg[9] = AIROHA_NPU_WLAN_MT7916;
	return NPU_MBOX_SUCCESS;
}

/* Only the matched cold configuration is accepted. No legacy command can
 * reset a live ring, enable firmware BA, or mutate a running payload pool. */
int hg_wifi_legacy_allowed(u32 *msg, u32 bytes, u32 type)
{
	u32 command = msg[1], band = msg[0] & 15;
	if (bytes != 12 || band > 1) return 0;
	if (type == 3) return command == 10 || command == 4;
	if (type != 1) return 0;
	if (command == 2) return band == 0;
	if (!hg_gate.epoch || hg_gate.run || hg_retired || hg_fw_stopped(&hg_gate) != HG_FW_WORKERS) return 0;
	switch (command) {
	case 0: return 1; /* BAR address; the host validates its topology. */
	case 1: return msg[2] == 1536;
	case 5: return !band && msg[2] == 3;
	case 8: return !band; /* SET8 validates the entire coherent page table. */
	case 9: case 12: return !band && msg[2] == 1;
	case 14: return !band && (msg[2] == 2 || msg[2] == 3);
	default: return 0;
	}
}

int hg_wifi_mail_ppe(u32 *msg, u32 bytes)
{
	if (hg_retired) return NPU_MBOX_EINVAL;
	return hg_ppe_configure(msg, bytes, hg_gate.epoch, hg_gate.run);
}

int hg_wifi_mail_tx(u32 *msg, u32 bytes)
{
	if (hg_retired)
		return NPU_MBOX_EINVAL;
	return hg_wifi_tx_configure(msg, bytes, hg_gate.epoch, hg_gate.run);
}

int hg_wifi_mail_pool(u32 *msg)
{
	u32 address = msg[2], base, i, page;

	if ((msg[0] & 15) || !hg_gate.epoch || hg_gate.run || hg_retired ||
	    (address & 3) || address < 0x80000000U || address >= 0xc0000000U ||
	    HG_FW_RX_PAGES * 4 > 0xc0000000U - address)
		return NPU_MBOX_EINVAL;
	base = (address & 0x3fffffffU) | NPU_ADDR_MASK;
	HG_FW_FENCE();
	for (i = 0; i < HG_FW_RX_PAGES; i++) {
		page = REG32(base + i * 4);
		if ((page & (HG_FW_RX_PAGE_BYTES - 1)) || page < 0x80000000U ||
		    page > 0xc0000000U - HG_FW_RX_PAGE_BYTES)
			return NPU_MBOX_EINVAL;
	}
	/* This private ABI stores a page table, never a contiguous pool base.
	 * On the HG target CMA is disabled; no fragile 22-MiB allocation. */
	wifi_pkt_buf_addr = address;
	HG_FW_FENCE();
	return NPU_MBOX_SUCCESS;
}

int hg_wifi_start_stop(u32 *msg)
{
	/* One DBDC transport, one coordinated start/stop across all workers.
	 * The ABI uses interface 0; per-band requests would permit cross-band
	 * use of the shared BA/pipeline memory during teardown. */
	if ((msg[0] & 15) || msg[2] > 1)
		return NPU_MBOX_EINVAL;
	if (!msg[2]) {
		if (!hg_ppe_can_reset()) return NPU_MBOX_EINVAL;
		hg_fw_stop(&hg_gate);
		hg_retired = 1;
		/* ACK is only acceptance. Host polls GET11 for all worker ACKs,
		 * stops WFDMA, and synchronizes host IRQ/NAPI before freeing. */
		return NPU_MBOX_SUCCESS;
	}
	if (hg_retired || !hg_gate.epoch || hg_gate.run ||
	    hg_fw_stopped(&hg_gate) != HG_FW_WORKERS ||
	    !hg_wifi_tx_ready() || !wifi_pkt_buf_addr ||
	    wifi_driver_model != AIROHA_NPU_WLAN_MT7916 ||
	    !rxd_2g_init_done || !rxd_5g_init_done ||
	    hostadpt_rx_init(0) || hostadpt_rx_init(1))
		return NPU_MBOX_ENODEV;
	return hg_fw_start(&hg_gate) ? NPU_MBOX_SUCCESS : NPU_MBOX_EINVAL;
}
#endif
