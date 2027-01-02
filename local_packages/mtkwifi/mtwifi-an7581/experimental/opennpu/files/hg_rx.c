/* SPDX-License-Identifier: GPL-2.0-only */
/* Reserve a complete scatter frame before publishing any host RX segment. */
#include "npu/internal.h"
#include "wifi/wifi.h"

#ifdef HG_MT7916_TRANSPORT
int hg_host_rx_room(unsigned int band, unsigned int segments)
{
	u32 base, count, head, i, index;

	if (band > 1 || !segments || segments > 7)
		return -1;
	base = REG32(HOSTADPT_RX_BASE_PTR(band));
	count = REG32(HOSTADPT_RX_MAX_CNT(band));
	head = REG32(HOSTADPT_RX_DMA_IDX(band));
	if (count != 512 || head >= count || (base & 3) ||
	    base < 0x80000000U || base > 0xc0000000U - 512 * 24)
		return -1;
	base = (base & 0x3fffffffU) | NPU_ADDR_MASK;
	HG_FW_FENCE();
	/* Match host_ring_submit's two spare slots. Core 3 is the only host
	 * producer; ARM can only free more slots while this frame is copied. */
	for (i = 0; i < segments + 2; i++) {
		index = (head + i) % count;
		if (REG32(base + index * 24) & 1)
			return 0;
	}
	HG_FW_FENCE();
	return 1;
}
#endif
