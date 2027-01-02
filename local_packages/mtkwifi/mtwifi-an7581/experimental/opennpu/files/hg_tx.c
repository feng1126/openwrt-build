/* SPDX-License-Identifier: GPL-2.0-only */
/* HG MT7916 host -> WFDMA transport. TX-free stays on the vendor event ring.
 * This is not PPE flow generation. No skb pointer is dereferenced by firmware.
 */
#include "npu/internal.h"
#include "wifi/wifi.h"
#include "wifi/hg_gate.h"

#ifdef HG_MT7916_TRANSPORT
#define HG_HOST_IN(b) (0x1ec0d0a0U + 16U * (b))
#define HG_HOST_DESC_BYTES 208U
#define HG_TX_META 76U

struct hg_tx_queue {
	struct hg_npu_fw_tx_config cfg;
	u32 input, input_count, input_head, radio_head;
	u32 configured, fault, submitted, full;
};
static struct hg_tx_queue hg_tx[2];

static u32 hg_dram_alias(u32 address, u32 size)
{
	if (!size || address < 0x80000000U || address >= 0xc0000000U ||
	    size > 0xc0000000U - address)
		return 0;
	return (address & 0x3fffffffU) | NPU_ADDR_MASK;
}

void hg_wifi_tx_reset(void)
{
	/* Only hart 0, with workers quiesced and before publishing a new epoch. */
	npu_memset(hg_tx, 0, sizeof(hg_tx));
}

u32 hg_wifi_tx_ready(void)
{
	return hg_tx[0].configured && hg_tx[1].configured &&
		!hg_tx[0].fault && !hg_tx[1].fault;
}

int hg_wifi_tx_configure(u32 *msg, u32 bytes, u32 epoch, u32 running)
{
	struct hg_npu_fw_tx_config *c = (void *)(msg + 2);
	u32 band = msg[0] & 15, input, count;
	struct hg_tx_queue *q;

	if (bytes != 8 + HG_FW_TX_CONFIG_WORDS * 4 || band > 1 || running ||
	    c->magic != HG_FW_MAGIC || c->abi != HG_FW_ABI || c->epoch != epoch || !epoch)
		return NPU_MBOX_EINVAL;
	if (c->count < 8 || c->count > 2048 || (c->descriptors & 15) ||
	    !hg_dram_alias(c->descriptors, c->count * 16) ||
	    c->stride < HG_TX_META || c->stride > 512 || (c->stride & 3) ||
	    (c->txwi & 3) || !hg_dram_alias(c->txwi, c->count * c->stride) ||
	    c->parse_length > 128 || !c->parse_length ||
	    c->layout > HG_FW_TX_LAYOUT_COPY ||
	    (c->layout == HG_FW_TX_LAYOUT_COPY &&
	     (c->parse_offset < HG_TX_META || c->parse_offset > c->stride ||
	      c->parse_length > c->stride - c->parse_offset)) ||
	    c->radio_regs < 0x20000000U || c->radio_regs > 0x2bfffff0U ||
	    (c->radio_regs & 15) || !c->token_count || c->token_count > 1024 ||
	    c->token_first >= 8192 || c->token_count > 8192 - c->token_first ||
	    (band == 0 && c->token_first + c->token_count > 4096) ||
	    (band == 1 && c->token_first < 4096))
		return NPU_MBOX_EINVAL;
	input = REG32(HG_HOST_IN(band));
	count = REG32(HG_HOST_IN(band) + 4);
	if (count != 1024 || (input & 15) ||
	    !hg_dram_alias(input, count * HG_HOST_DESC_BYTES) ||
	    REG32(HG_HOST_IN(band) + 8) || REG32(HG_HOST_IN(band) + 12) ||
	    REG32(c->radio_regs) != c->descriptors ||
	    REG32(c->radio_regs + 4) != c->count ||
	    REG32(c->radio_regs + 8) || REG32(c->radio_regs + 12))
		return NPU_MBOX_ENODEV;
	q = &hg_tx[band];
	if (q->configured)
		return NPU_MBOX_EINVAL;
	npu_memcpy(&q->cfg, c, sizeof(*c));
	q->input = hg_dram_alias(input, count * HG_HOST_DESC_BYTES);
	q->input_count = count;
	q->input_head = q->radio_head = 0;
	HG_FW_FENCE();
	q->configured = 1;
	return NPU_MBOX_SUCCESS;
}

/* Core 3 is the only producer for both host TX and PPE egress. Zero
 * publishes a descriptor, one is prepublication ring-full, negative retains
 * payload ownership because a posted PCIe write may have reached the card. */
int hg_wifi_radio_frame(u32 band, const void *metadata, u32 payload, u32 length, u32 token)
{
	struct hg_tx_queue *q;
	struct hg_npu_fw_tx_config *c;
	u32 dma, free, txd, txwi, txwi_phys, word, i, copy;
	if (band > 1) return -1;
	q = &hg_tx[band]; c = &q->cfg;
	if (!q->configured || q->fault) return -1;
	if (!metadata || length < 14 || length > 3500 || !hg_dram_alias(payload, length) ||
	    token < band * 4096 || token >= (band + 1) * 4096) { q->fault = 2; return -1; }
	dma = REG32(c->radio_regs + 12);
	if (dma >= c->count) { q->fault = 3; return -1; }
	free = (dma + c->count - q->radio_head - 1) % c->count;
	if (free < 5) { q->full++; return 1; }
	txd = hg_dram_alias(c->descriptors, c->count * 16) + q->radio_head * 16;
	txwi_phys = c->txwi + q->radio_head * c->stride;
	txwi = hg_dram_alias(txwi_phys, c->stride);
	npu_memset((void *)txwi, 0, c->stride);
	npu_memcpy((void *)txwi, metadata, HG_TX_META);
	REG32(txwi + 32) = (REG32(txwi + 32) & 0xffffU) | (token << 16);
	/* Preserve flags/BSS/WCID and the assigned token. Rebase to the coherent
	 * payload owned until host-consumption AND the actual TX-free event. */
	REG32(txwi + 36) = (REG32(txwi + 36) & 0x00ffffffU) | 0x01000000U;
	REG32(txwi + 40) = payload;
	for (i = 1; i < 6; i++) REG32(txwi + 40 + 4 * i) = 0;
	for (i = 0; i < 3; i++) REG32(txwi + 64 + 4 * i) = 0;
	REG32(txwi + 64) = length;
	REG32(txd) = txwi_phys;
	REG32(txd + 12) = 0;
	copy = length < c->parse_length ? length : c->parse_length;
	if (c->layout == HG_FW_TX_LAYOUT_COPY) {
		npu_memcpy((void *)(txwi + c->parse_offset),
			(void *)hg_dram_alias(payload, length), copy);
		REG32(txd + 8) = 0;
		word = (c->stride << 16) | 0x40000000U;
	} else {
		REG32(txd + 8) = payload;
		word = (HG_TX_META << 16) | copy | 0x4000U;
	}
	HG_FW_FENCE();
	REG32(txd + 4) = word;
	q->radio_head = (q->radio_head + 1) % c->count;
	HG_FW_FENCE();
	REG32(c->radio_regs + 8) = q->radio_head;
	HG_FW_FENCE();
	/* Flush the posted PCIe doorbell before reporting host consumption.
	 * Peer teardown fences then wait for the radio DMA consumer as well. */
	if (REG32(c->radio_regs + 8) != q->radio_head) {
		q->fault = 4;
		return -1;
	}
	return 0;
}

void hg_wifi_tx_poll(u32 band)
{
	struct hg_tx_queue *q = &hg_tx[band];
	struct hg_npu_fw_tx_config *c = &q->cfg;
	u32 budget = 16, producer, in, ctrl, length, payload, token;

	if (!q->configured || q->fault)
		return;
	while (budget--) {
		producer = REG32(HG_HOST_IN(band) + 8);
		if (producer >= q->input_count) { q->fault = 1; return; }
		if (q->input_head == producer)
			return;
		in = q->input + q->input_head * HG_HOST_DESC_BYTES;
		ctrl = REG32(in);
		HG_FW_FENCE();
		if (!(ctrl & 1))
			return;
		length = (ctrl >> 18) & 8191;
		payload = REG32(in + 4);
		token = (REG32(in + 48) >> 16) & 0xffff; /* TXP token at metadata+34. */
		if ((ctrl & 0x80000000U) || ((ctrl >> 1) & 0x1ffff) != HG_TX_META ||
		    length < 14 || length > 3500 || !hg_dram_alias(payload, length) ||
		    token < c->token_first || token - c->token_first >= c->token_count) {
			q->fault = 2; return;
		}
		if (hg_wifi_radio_frame(band, (void *)(in + 16), payload, length, token)) return;
		/* Descriptor consumption is NOT a payload/TX-free completion. */
		q->input_head = (q->input_head + 1) % q->input_count;
		HG_FW_FENCE();
		REG32(HG_HOST_IN(band) + 12) = q->input_head;
		q->submitted++;
	}
}
#endif
