/* SPDX-License-Identifier: GPL-2.0-only */
/* Matched AN7581 PPE channels. Vendor RX security/BA runs before ingress. */
#include "npu/internal.h"
#include "wifi/wifi.h"
#include "wifi/hg_npu_ppe_abi.h"
#include "wifi/hg_npu_ppe_packet.h"

#ifdef HG_MT7916_PPE
#define HG_PPE_PREFIX 0x4847494eU
#define HG_PPE_ETH_OFFSET 128U
#define HG_PPE_BAD_ID 0xffffffffU
#define HG_PPE_RX_RUNNING 1U
#define HG_PPE_DMA_QUIET 2U

struct hg_ppe_prefix {
	u32 magic, metadata, length, priority, info, next, state, reserved;
};
struct hg_ppe_firmware {
	struct hg_npu_ppe_config cfg;
	struct hg_npu_ppe_status saved;
	u32 control, ingress, completions, stations, table, rx_ring;
	u32 ingress_head, done_head, rx_head[2];
	u32 ret_head, ret_tail, rx_live, tx_live, fault;
	u32 free_count, free_ids[HG_PPE_BUFFER_COUNT];
	u16 ring_ids[2][HG_PPE_TDMA_COUNT];
	u8 pending[2][HG_PPE_TOKEN_COUNT];
	volatile u32 configured, active, stopping, retired;
};
static struct hg_ppe_firmware hp;
static u32 hg_ppe_mutex = 30;
static u32 hg_ppe_lifetime = 31;

static u32 hg_ppe_alias(u32 address, u32 size)
{
	if ((address & 3) || address < 0x80000000U || address >= 0xc0000000U ||
	    !size || size > 0xc0000000U - address) return 0;
	return (address & 0x3fffffffU) | NPU_ADDR_MASK;
}

static struct hg_npu_ppe_control *hg_ppe_control(void)
{
	return (struct hg_npu_ppe_control *)hp.control;
}

static struct hg_ppe_prefix *hg_ppe_prefix(u32 id)
{
	if (id >= HG_FW_RX_PAGES || !wifi_pkt_buf_addr) return NULL;
	return (struct hg_ppe_prefix *)wifi_pkt_va(id);
}

static void hg_ppe_fault(u32 fault)
{
	if (!hp.fault) hp.fault = fault;
	if (hp.control) {
		HG_FW_FENCE();
		REG32(hp.control + 36) = hp.fault;
	}
}

int hg_ppe_can_reset(void)
{
	return !hp.configured || hp.retired;
}

void hg_ppe_reset(void)
{
	/* Called only after all previous workers/hardware were stopped, before
	 * SET34 resets the shared 5600 RX buffer IDs. No old pointer survives. */
	npu_memset(&hp, 0, sizeof(hp));
	hp.ret_head = hp.ret_tail = HG_PPE_BAD_ID;
}

u32 hg_ppe_ready(void)
{
	return hp.configured && hp.active && !hp.retired && !hp.fault;
}

static int hg_ppe_stop_dma(u32 mask)
{
	u32 start = csr_read(mcycle), value;
	value = REG32(TDMA_GLB_CFG);
	if (value == 0xffffffffU) return -1;
	REG32(TDMA_GLB_CFG) = value & ~mask;
	HG_FW_FENCE();
	while ((value = REG32(TDMA_GLB_CFG)) & (mask << 1)) {
		if (value == 0xffffffffU || (u32)(csr_read(mcycle) - start) > 2000000U) return -1;
	}
	return (value & mask) ? -1 : 0;
}

static int hg_ppe_sram_ok(u32 address, u32 bytes)
{
	return !(address & 31) && address >= 0x3e800000U &&
		address <= 0x3e878000U - bytes;
}

int hg_ppe_configure(u32 *msg, u32 bytes, u32 epoch, u32 running)
{
	struct hg_npu_ppe_config *c = (void *)(msg + 2);
	struct hg_npu_ppe_control *control;
	u32 i, band, desc, physical, tx_ring;
	u32 address[6], size[6];

	if (bytes != 8 + HG_PPE_CONFIG_WORDS * 4 || (msg[0] & 15) || hp.configured || running ||
	    c->magic != HG_PPE_MAGIC || c->abi != HG_FW_ABI || !epoch || c->epoch != epoch ||
	    c->ingress_count != HG_PPE_INGRESS_COUNT || c->capacity != HG_PPE_BUFFER_BYTES ||
	    c->buffer_count != HG_PPE_BUFFER_COUNT || c->station_count != HG_PPE_STATION_COUNT ||
	    c->completion_count != HG_PPE_COMPLETION_COUNT || c->tdma_count != HG_PPE_TDMA_COUNT ||
	    c->token_first0 != HG_PPE_TOKEN_FIRST(0) || c->token_first1 != HG_PPE_TOKEN_FIRST(1) ||
	    c->token_count != HG_PPE_TOKEN_COUNT || c->reserved[0] || c->reserved[1] ||
	    !wifi_pkt_buf_addr || !hg_wifi_tx_ready()) return NPU_MBOX_EINVAL;
	address[0] = c->control; size[0] = sizeof(*control);
	address[1] = c->ingress; size[1] = HG_PPE_INGRESS_COUNT * 16;
	address[2] = c->completions; size[2] = HG_PPE_COMPLETION_COUNT * 8;
	address[3] = c->stations; size[3] = HG_PPE_STATION_COUNT * 128;
	address[4] = c->buffers; size[4] = HG_PPE_BUFFER_COUNT * 4;
	address[5] = 0; size[5] = 0;
	for (i = 0; i < 5; i++) {
		u32 j;
		if (!hg_ppe_alias(address[i], size[i])) return NPU_MBOX_EINVAL;
		for (j = 0; j < i; j++)
			if (address[i] < address[j] + size[j] && address[j] < address[i] + size[i]) return NPU_MBOX_EINVAL;
	}
	control = (void *)hg_ppe_alias(c->control, sizeof(*control));
	HG_FW_FENCE();
	if (control->epoch != epoch || control->run || control->ingress_producer || control->ingress_consumer ||
	    control->done_producer || control->done_consumer || control->fence_request || control->fence_ack ||
	    control->flags || control->fault || control->rx_live || control->tx_live) return NPU_MBOX_EINVAL;
	for (i = 0; i < HG_PPE_BUFFER_COUNT; i++) {
		physical = REG32(hg_ppe_alias(c->buffers, HG_PPE_BUFFER_COUNT * 4) + i * 4);
		if (!hg_ppe_alias(physical, HG_PPE_BUFFER_BYTES)) return NPU_MBOX_EINVAL;
	}
	for (i = 0; i < HG_PPE_INGRESS_COUNT; i++) {
		desc = hg_ppe_alias(c->ingress, HG_PPE_INGRESS_COUNT * 16) + i * 16;
		if (REG32(desc) || !hg_ppe_alias(REG32(desc + 4), HG_PPE_BUFFER_BYTES)) return NPU_MBOX_EINVAL;
	}
	/* Reserve before programming either engine; the HG preset does not
	 * allocate the unused firmware BA tables (BA remains in the vendor). */
	tx_ring = sram_buf_alloc(132);
	desc = sram_buf_alloc(133);
	if (!hg_ppe_sram_ok(tx_ring, 2 * 1024 * 32) ||
	    !hg_ppe_sram_ok(desc, 2 * HG_PPE_TDMA_COUNT * 32)) return NPU_MBOX_EINVAL;
	npu_memcpy(&hp.cfg, c, sizeof(*c));
	hp.control = (u32)control;
	hp.ingress = hg_ppe_alias(c->ingress, HG_PPE_INGRESS_COUNT * 16);
	hp.completions = hg_ppe_alias(c->completions, HG_PPE_COMPLETION_COUNT * 8);
	hp.stations = hg_ppe_alias(c->stations, HG_PPE_STATION_COUNT * 128);
	hp.table = hg_ppe_alias(c->buffers, HG_PPE_BUFFER_COUNT * 4);
	hp.rx_ring = desc;
	hp.ret_head = hp.ret_tail = HG_PPE_BAD_ID;
	/* From this point an error may have partially published DMA addresses. */
	hp.configured = 1;
	if (hg_ppe_stop_dma(5)) { hg_ppe_fault(1); return NPU_MBOX_EINVAL; }
	tdma_tx_init();
	if (hg_ppe_stop_dma(5)) { hg_ppe_fault(1); return NPU_MBOX_EINVAL; }
	REG32(TDMA_RX_CFG) |= 0x80000000U;
	for (band = 0; band < 2; band++) {
		u32 base = hp.rx_ring + band * HG_PPE_TDMA_COUNT * 32;
		for (i = 0; i < HG_PPE_TDMA_COUNT; i++) {
			u32 id = band * HG_PPE_TDMA_COUNT + i;
			desc = base + i * 32;
			npu_memset((void *)desc, 0, 32);
			REG32(desc + 8) = REG32(hp.table + id * 4);
			REG32(desc + 4) = HG_PPE_BUFFER_BYTES;
			hp.ring_ids[band][i] = id;
		}
		HG_FW_FENCE();
		REG32(TDMA_RX_BASE_PTR(band)) = base & 0x1fffffffU;
		REG32(TDMA_RX_BASE_PTR(band) + 4) = (REG32(TDMA_RX_BASE_PTR(band) + 4) & ~0x1fffU) | HG_PPE_TDMA_COUNT;
		hp.rx_head[band] = REG32(TDMA_RX_BASE_PTR(band) + 12);
		if (hp.rx_head[band] >= HG_PPE_TDMA_COUNT) { hg_ppe_fault(2); return NPU_MBOX_EINVAL; }
		REG32(TDMA_RX_BASE_PTR(band) + 8) = (hp.rx_head[band] + HG_PPE_TDMA_COUNT - 1) % HG_PPE_TDMA_COUNT;
		tdma_tx_sw_idx[band] = REG32(TDMA_TX_RING0_DMA_IDX + band * 16);
		if (tdma_tx_sw_idx[band] >= 1024) { hg_ppe_fault(2); return NPU_MBOX_EINVAL; }
		REG32(TDMA_TX_RING0_IDX + band * 16) = tdma_tx_sw_idx[band];
		/* Resume idle hardware at its real consumer; never write a DMA index. */
	}
	hp.free_count = 0;
	for (i = 2 * HG_PPE_TDMA_COUNT; i < HG_PPE_BUFFER_COUNT; i++) hp.free_ids[hp.free_count++] = i;
	HG_FW_FENCE();
	control->flags = HG_PPE_DMA_QUIET;
	return NPU_MBOX_SUCCESS;
}

static void hg_ppe_save_status(struct hg_npu_ppe_status *s)
{
	npu_memset(s, 0, sizeof(*s));
	s->magic = HG_PPE_MAGIC;
	s->epoch = hp.cfg.epoch;
	s->ready = hg_ppe_ready();
	s->rx_live = hp.rx_live;
	s->tx_live = hp.tx_live;
	s->fault = hp.fault;
	if (hp.control) {
		HG_FW_FENCE();
		s->tdma_flags = hg_ppe_control()->tdma_flags;
		s->fence_ack = hg_ppe_control()->fence_ack;
	} else if (hp.retired) {
		s->tdma_flags = hp.saved.tdma_flags;
		s->fence_ack = hp.saved.fence_ack;
	}
}

int hg_ppe_get(u32 *msg, u32 bytes)
{
	struct hg_npu_ppe_status s;
	if (bytes != 8 + HG_PPE_INFO_WORDS * 4 || (msg[0] & 15)) return NPU_MBOX_EINVAL;
	hg_ppe_save_status(&s);
	npu_memcpy(msg + 2, &s, sizeof(s));
	return NPU_MBOX_SUCCESS;
}

int hg_ppe_run(u32 *msg, u32 bytes)
{
	struct hg_npu_ppe_control *control;
	u32 value, band;
	if (bytes != 12 || (msg[0] & 15) || !hp.configured || hp.retired || hp.fault) return NPU_MBOX_EINVAL;
	control = hg_ppe_control();
	HG_FW_FENCE();
	if (msg[2] == 1) {
		if (hp.active || hp.stopping || control->fence_request) return NPU_MBOX_EINVAL;
		REG32(TDMA_GLB_CFG) |= 5;
		HG_FW_FENCE();
		if ((REG32(TDMA_GLB_CFG) & 5) != 5) { hg_ppe_fault(3); return NPU_MBOX_EINVAL; }
		hp.active = 1;
		control->run = 1;
		control->flags = HG_PPE_RX_RUNNING;
		control->tdma_flags = 5;
		HG_FW_FENCE();
		return NPU_MBOX_SUCCESS;
	}
	/* The host first gates ingress and new binds, and fences core 3. */
	if (!control->fence_request || control->fence_ack != control->fence_request ||
	    control->ingress_producer != control->ingress_consumer) return NPU_MBOX_EINVAL;
	if (msg[2] == 0) {
		hp.active = 0;
		hp.stopping = 1;
		control->run = 0;
		if (hg_ppe_stop_dma(4)) { hg_ppe_fault(4); return NPU_MBOX_EINVAL; }
		control->tdma_flags = REG32(TDMA_GLB_CFG) & 15;
		HG_FW_FENCE();
		return NPU_MBOX_SUCCESS;
	}
	if (msg[2] != 2) return NPU_MBOX_EINVAL;
	hw_mutex_lock(&hg_ppe_lifetime);
	if (!hp.stopping || hp.rx_live || hp.tx_live || hp.ret_head != HG_PPE_BAD_ID ||
	    control->done_producer != control->done_consumer || (REG32(PPE_WIFI_BUF_CNT) & 0xffff)) { hw_mutex_unlock(&hg_ppe_lifetime); return NPU_MBOX_EINVAL; }
	for (band = 0; band < 2; band++)
		if (REG32(TDMA_TX_RING0_IDX + band * 16) != REG32(TDMA_TX_RING0_DMA_IDX + band * 16)) { hw_mutex_unlock(&hg_ppe_lifetime); return NPU_MBOX_EINVAL; }
	if (hg_ppe_stop_dma(5)) { hg_ppe_fault(5); hw_mutex_unlock(&hg_ppe_lifetime); return NPU_MBOX_EINVAL; }
	for (band = 0; band < 2; band++) {
		REG32(TDMA_RX_BASE_PTR(band)) = 0;
		REG32(TDMA_RX_BASE_PTR(band) + 4) &= ~0x1fffU;
		REG32(TDMA_TX_RING0_BASE + band * 16) = 0;
		REG32(TDMA_TX_RING0_CFG + band * 16) = 0;
		HG_FW_FENCE();
		value = REG32(TDMA_RX_BASE_PTR(band)) | (REG32(TDMA_RX_BASE_PTR(band) + 4) & 0x1fffU) |
			REG32(TDMA_TX_RING0_BASE + band * 16) | REG32(TDMA_TX_RING0_CFG + band * 16);
		if (value) { hg_ppe_fault(6); hw_mutex_unlock(&hg_ppe_lifetime); return NPU_MBOX_EINVAL; }
	}
	control->flags = HG_PPE_DMA_QUIET;
	control->tdma_flags = 0;
	HG_FW_FENCE();
	hg_ppe_save_status(&hp.saved);
	hp.retired = 1;
	/* GET12 and late IRQs must not follow host pointers after final STOP. */
	hp.control = hp.ingress = hp.completions = hp.stations = hp.table = 0;
	HG_FW_FENCE();
	hw_mutex_unlock(&hg_ppe_lifetime);
	return NPU_MBOX_SUCCESS;
}

static void hg_ppe_statistics(u32 band, u32 bytes, u32 transmit)
{
	struct hg_npu_ppe_control *c = hg_ppe_control();
	u32 *packets_low, *packets_high, *bytes_low, *bytes_high, previous;
	if (band > 1) return;
	packets_low = transmit ? c->tx_packets_low : c->rx_packets_low;
	packets_high = transmit ? c->tx_packets_high : c->rx_packets_high;
	bytes_low = transmit ? c->tx_bytes_low : c->rx_bytes_low;
	bytes_high = transmit ? c->tx_bytes_high : c->rx_bytes_high;
	c->stats_sequence++;
	HG_FW_FENCE();
	if (++packets_low[band] == 0) packets_high[band]++;
	previous = bytes_low[band];
	bytes_low[band] += bytes;
	if (bytes_low[band] < previous) bytes_high[band]++;
	HG_FW_FENCE();
	c->stats_sequence++;
	HG_FW_FENCE();
}

/* Core 0's PPE-return IRQ owns the other end of this linked queue. Each
 * node lives in its still-owned 4096-byte RX page, so no extra SRAM queue or
 * unbounded allocation is needed. Both ends use hardware mutex 30. */
int hg_ppe_handle_return(u32 id, u32 info, u32 free_only)
{
	struct hg_ppe_prefix *prefix;
	if (!hp.configured) return 0;
	if (hp.retired || !hp.control) return 1;
	prefix = hg_ppe_prefix(id);
	if (!prefix || prefix->magic != HG_PPE_PREFIX || prefix->state != 1) {
		hg_ppe_fault(20);
		return 1;
	}
	hw_mutex_lock(&hg_ppe_mutex);
	HG_FW_FENCE();
	if (free_only) {
		prefix->magic = 0;
		prefix->state = 0;
		if (!hp.rx_live) hg_ppe_fault(21);
		else hp.rx_live--;
		hg_ppe_control()->rx_live = hp.rx_live;
	} else {
		prefix->info = info;
		prefix->next = HG_PPE_BAD_ID;
		prefix->state = 2;
		HG_FW_FENCE();
		if (hp.ret_tail != HG_PPE_BAD_ID) {
			struct hg_ppe_prefix *tail = hg_ppe_prefix(hp.ret_tail);
			if (!tail) { hg_ppe_fault(22); goto unlock; }
			tail->next = id;
		} else hp.ret_head = id;
		hp.ret_tail = id;
	}
unlock:
	HG_FW_FENCE();
	hw_mutex_unlock(&hg_ppe_mutex);
	if (free_only && !hp.fault) buf_id_free(0, 0, id);
	return 1;
}

static void hg_ppe_return_poll(void)
{
	struct hg_ppe_prefix *prefix;
	u32 budget = 16, id, metadata, band, bss, wcid, data, length, info, priority;
	while (budget-- && !hp.fault) {
		hw_mutex_lock(&hg_ppe_mutex);
		HG_FW_FENCE();
		id = hp.ret_head;
		hw_mutex_unlock(&hg_ppe_mutex);
		if (id == HG_PPE_BAD_ID) return;
		prefix = hg_ppe_prefix(id);
		if (!prefix || prefix->magic != HG_PPE_PREFIX || prefix->state != 2) { hg_ppe_fault(23); return; }
		metadata = prefix->metadata;
		band = metadata & 1; bss = (metadata >> 8) & 255; wcid = metadata >> 16;
		length = prefix->length; priority = prefix->priority; info = prefix->info;
		if (length < 14 || length > HG_PPE_BUFFER_BYTES || wcid >= HG_PPE_STATION_COUNT || priority > 7) {
			hg_ppe_fault(24); return;
		}
		if (hg_host_rx_room(band, 1) <= 0) return;
		data = HG_PPE_DATA(HG_PPE_RX_ETHERNET, band, bss, wcid, priority);
		if (host_ring_submit(wifi_pkt_dma(id) + HG_PPE_ETH_OFFSET, length, band,
			info & PPE_WIFI_BUF_WCID, (info >> 16) & 31, 0, length, 1, data)) {
			hg_ppe_fault(25); return;
		}
		/* Host copy completed before the buffer ID can be reused. */
		hw_mutex_lock(&hg_ppe_mutex);
		HG_FW_FENCE();
		hp.ret_head = prefix->next;
		if (hp.ret_head == HG_PPE_BAD_ID) hp.ret_tail = HG_PPE_BAD_ID;
		prefix->magic = prefix->state = 0;
		if (!hp.rx_live) hg_ppe_fault(26); else hp.rx_live--;
		hg_ppe_control()->rx_live = hp.rx_live;
		hg_ppe_control()->rx_return++;
		HG_FW_FENCE();
		hw_mutex_unlock(&hg_ppe_mutex);
		if (!hp.fault) buf_id_free(0, band, id);
	}
}

static void hg_ppe_ingress_poll(void)
{
	struct hg_npu_ppe_control *c = hg_ppe_control();
	u32 budget = 16, producer, d, ctrl, length, physical, source, metadata, band;
	s32 id;
	struct hg_ppe_prefix *prefix;
	while (budget-- && !hp.fault) {
		producer = REG32((u32)&c->ingress_producer);
		if (producer >= HG_PPE_INGRESS_COUNT) { hg_ppe_fault(30); return; }
		if (producer == hp.ingress_head) return;
		d = hp.ingress + hp.ingress_head * 16;
		ctrl = REG32(d);
		HG_FW_FENCE();
		length = ctrl >> 16;
		physical = REG32(d + 4); source = hg_ppe_alias(physical, length);
		metadata = REG32(d + 8); band = metadata & 1;
		if (!(ctrl & 1) || (ctrl & 0xfffe) || length < 14 || length > HG_PPE_BUFFER_BYTES || !source ||
		    (metadata & 0xfe) || !(metadata >> 16) || (metadata >> 16) >= HG_PPE_STATION_COUNT ||
		    REG32(d + 12) > 7 || !hg_ppe_packet_supported((u8 *)source, length, length)) {
			hg_ppe_fault(31); return;
		}
		id = buf_id_alloc_hw(0, band);
		if (id < 0) return;
		prefix = hg_ppe_prefix(id);
		if (!prefix) { hg_ppe_fault(32); return; }
		npu_memset(prefix, 0, sizeof(*prefix));
		prefix->magic = HG_PPE_PREFIX;
		prefix->metadata = metadata;
		prefix->length = length;
		prefix->priority = REG32(d + 12);
		prefix->state = 1;
		npu_memcpy((u8 *)prefix + HG_PPE_ETH_OFFSET, (void *)source, length);
		hw_mutex_lock(&hg_ppe_mutex);
		HG_FW_FENCE();
		hp.rx_live++;
		c->rx_live = hp.rx_live;
		HG_FW_FENCE();
		hw_mutex_unlock(&hg_ppe_mutex);
		/* The bridge-copy DMA / FE consumes a physical address, not the
		 * RV32 uncached alias. The prefix remains private to the return ISR. */
		if (tdma_tx_submit(id, length, wifi_pkt_dma(id) + HG_PPE_ETH_OFFSET, band)) {
			hw_mutex_lock(&hg_ppe_mutex);
			HG_FW_FENCE();
			prefix->magic = prefix->state = 0;
			hp.rx_live--; c->rx_live = hp.rx_live;
			HG_FW_FENCE();
			hw_mutex_unlock(&hg_ppe_mutex);
			buf_id_free(0, band, id);
			return;
		}
		/* No further reference to the ARM input payload exists. */
		REG32(d) = 0;
		HG_FW_FENCE();
		hp.ingress_head = (hp.ingress_head + 1) % HG_PPE_INGRESS_COUNT;
		c->ingress_consumer = hp.ingress_head;
		c->rx_count++;
		hg_ppe_statistics(band, length, 0);
		HG_FW_FENCE();
	}
}

static void hg_ppe_completion_poll(void)
{
	struct hg_npu_ppe_control *c = hg_ppe_control();
	u32 budget = 256, producer, d, token, band, id;
	while (budget--) {
		producer = REG32((u32)&c->done_producer);
		if (producer >= HG_PPE_COMPLETION_COUNT) { hg_ppe_fault(40); return; }
		if (producer == hp.done_head) return;
		d = hp.completions + hp.done_head * 8;
		HG_FW_FENCE();
		token = REG32(d);
		if (REG32(d + 4) != hp.cfg.epoch) { hg_ppe_fault(41); return; }
		if (token >= HG_PPE_TOKEN_FIRST(0) && token - HG_PPE_TOKEN_FIRST(0) < HG_PPE_TOKEN_COUNT) band = 0;
		else if (token >= HG_PPE_TOKEN_FIRST(1) && token - HG_PPE_TOKEN_FIRST(1) < HG_PPE_TOKEN_COUNT) band = 1;
		else { hg_ppe_fault(42); return; }
		id = token - HG_PPE_TOKEN_FIRST(band);
		/* Unknown/duplicate events never release an arbitrary slot. */
		if (id < HG_PPE_BUFFER_COUNT && hp.pending[band][id]) {
			hp.pending[band][id] = 0;
			if (!hp.tx_live || hp.free_count >= HG_PPE_BUFFER_COUNT) { hg_ppe_fault(43); return; }
			hp.tx_live--;
			hp.free_ids[hp.free_count++] = id;
			c->tx_live = hp.tx_live;
		}
		hp.done_head = (hp.done_head + 1) % HG_PPE_COMPLETION_COUNT;
		HG_FW_FENCE();
		c->done_consumer = hp.done_head;
		HG_FW_FENCE();
	}
}

static int hg_ppe_station_snapshot(u32 wcid, u32 band, u32 bss, u32 packet,
	struct hg_npu_ppe_station *snapshot)
{
	u32 address, sequence, after, i;
	u32 *words = (u32 *)snapshot->metadata;
	if (!wcid || wcid >= HG_PPE_STATION_COUNT || bss > 127) return 0;
	address = hp.stations + wcid * sizeof(*snapshot);
	sequence = REG32(address);
	if (!sequence || (sequence & 1)) return 0;
	HG_FW_FENCE();
	npu_memcpy(snapshot, (void *)address, sizeof(*snapshot));
	HG_FW_FENCE();
	after = REG32(address);
	if (sequence != after || snapshot->sequence != sequence || !snapshot->generation ||
	    snapshot->flags != HG_PPE_STATION_AUTHORIZED || snapshot->wcid != wcid ||
	    snapshot->band != band || snapshot->bss != bss || snapshot->overhead != 32) return 0;
	for (i = 0; i < 6; i++) if (snapshot->address[i] != *(volatile u8 *)(packet + i)) return 0;
	/* A real normal vendor TX descriptor, using hardware PN/sequence/rate.
	 * Do not replay a per-packet software PN, sequence, PID or checksum seed. */
	if ((words[1] & 0x3ff) != wcid || ((words[1] >> 30) & 1) != band ||
	    (words[1] & (0x3U << 16)) || (words[1] & (0x7U << 20)) ||
	    (words[1] & ((3U << 18) | (1U << 23))) || (words[2] & 0x8000c400U) ||
	    (words[3] & 0xc0000000U) || snapshot->metadata[36] != bss ||
	    ((words[8] & 0xffffU) & ~0x83U) || !(words[8] & 0x80U)) return 0;
	words[4] = 0;
	words[5] &= ~0x5ffU; /* No host PID/TXS request. Keep normal MCU status. */
	words[7] &= ~0x30000000U; /* PPE already materialized IP/L4 checksums. */
	return 1;
}

static int hg_ppe_slow(u32 physical, u32 length, u32 band, u32 bss, u32 wcid, u32 priority)
{
	u32 data;
	if (hg_host_rx_room(band, 1) <= 0) return 1;
	data = HG_PPE_DATA(HG_PPE_TX_SLOW, band, bss, wcid, priority);
	if (host_ring_submit(physical, length, band, 0, 0, 0, length, 1, data)) {
		hg_ppe_fault(50); return -1;
	}
	hg_ppe_control()->tx_slow++;
	return 0;
}

static void hg_ppe_egress_poll(u32 ring)
{
	struct hg_npu_ppe_station snapshot;
	struct hg_npu_ppe_control *c = hg_ppe_control();
	u32 budget = 16, d, w1, w4, w6, band, bss, wcid, priority, length, id, physical, packet, fresh;
	int result, direct;
	while (budget-- && !hp.fault && hp.active && !REG32((u32)&c->fence_request)) {
		d = hp.rx_ring + (ring * HG_PPE_TDMA_COUNT + hp.rx_head[ring]) * 32;
		w1 = REG32(d + 4);
		if (!(w1 & 0x80000000U)) return;
		HG_FW_FENCE();
		id = hp.ring_ids[ring][hp.rx_head[ring]];
		physical = REG32(d + 8);
		length = w1 & 0xffffU;
		w4 = REG32(d + 16); w6 = REG32(d + 24);
		band = (w4 >> 25) & 1; wcid = (w4 >> 14) & 0x7ff;
		bss = (w6 >> 24) & 0x7f; priority = (w4 >> 26) & 15;
		packet = hg_ppe_alias(physical, length);
		if (id >= HG_PPE_BUFFER_COUNT || physical != REG32(hp.table + id * 4) ||
		    length < 14 || length > HG_PPE_BUFFER_BYTES || !packet) { hg_ppe_fault(51); return; }
		fresh = id;
		direct = hp.free_count && !priority &&
			hg_ppe_packet_supported((u8 *)packet, length, length) &&
			hg_ppe_station_snapshot(wcid, band, bss, packet, &snapshot);
		if (direct) {
			u32 *words = (u32 *)snapshot.metadata;
			if (hp.pending[band][id]) { hg_ppe_fault(52); return; }
			words[0] = (words[0] & ~0xffffU) | (length + snapshot.overhead);
			hp.pending[band][id] = 1;
			hp.tx_live++;
			c->tx_live = hp.tx_live;
			HG_FW_FENCE();
			result = hg_wifi_radio_frame(band, snapshot.metadata, physical, length, HG_PPE_TOKEN_FIRST(band) + id);
			if (result < 0) { hg_ppe_fault(53); return; } /* uncertain DMA: retain */
			if (!result) {
				fresh = hp.free_ids[--hp.free_count];
				c->tx_count++;
				hg_ppe_statistics(band, length, 1);
			} else {
				hp.pending[band][id] = 0;
				hp.tx_live--; c->tx_live = hp.tx_live;
				direct = 0; /* ring-full was proven before publication */
			}
		}
		if (!direct) {
			result = hg_ppe_slow(physical, length, band, bss, wcid, priority);
			if (result) return;
		}
		/* Radio-owned payload is replaced with a spare. A slow copy has
		 * completed, so that case can reuse the same TDMA buffer safely. */
		REG32(d + 8) = REG32(hp.table + fresh * 4);
		hp.ring_ids[ring][hp.rx_head[ring]] = fresh;
		HG_FW_FENCE();
		REG32(d + 4) = HG_PPE_BUFFER_BYTES;
		HG_FW_FENCE();
		REG32(TDMA_RX_BASE_PTR(ring) + 8) = hp.rx_head[ring];
		HG_FW_FENCE();
		hp.rx_head[ring] = (hp.rx_head[ring] + 1) % HG_PPE_TDMA_COUNT;
	}
}

void hg_ppe_poll(void)
{
	struct hg_npu_ppe_control *c;
	u32 request;
	hw_mutex_lock(&hg_ppe_lifetime);
	if (!hp.configured || hp.retired || !hp.control) goto out;
	c = hg_ppe_control();
	hg_ppe_completion_poll();
	if (hp.fault) goto out;
	hg_ppe_return_poll();
	if (hp.active) hg_ppe_ingress_poll();
	if (hp.fault) goto out;
	request = REG32((u32)&c->fence_request);
	if (request) {
		HG_FW_FENCE();
		c->fence_ack = request;
		HG_FW_FENCE();
		goto out;
	}
	if (hp.active) {
		hg_ppe_egress_poll(0);
		hg_ppe_egress_poll(1);
	}
out:
	hw_mutex_unlock(&hg_ppe_lifetime);
}
#endif
