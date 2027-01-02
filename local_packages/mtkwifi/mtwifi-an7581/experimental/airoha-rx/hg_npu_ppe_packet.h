/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_PPE_PACKET_H
#define HG_NPU_PPE_PACKET_H
/* Supported fast-path subset. Control, multicast, VLAN, fragments, IPv6
 * extension/jumbo and unsupported headers remain on the ordinary host path. */
static inline unsigned int hg_ppe_be16(const unsigned char *p)
{
	return ((unsigned int)p[0] << 8) | p[1];
}

static inline int hg_ppe_packet_supported(const unsigned char *p,
	unsigned int bytes, unsigned int available)
{
	unsigned int type, ip, transport, protocol, header, payload;
	if (!p || bytes < 14 || bytes > 2048 || available > bytes || available < 14 || ((p[0] | p[6]) & 1)) return 0;
	type = hg_ppe_be16(p + 12);
	if (type == 0x0800) {
		if (available < 34 || (p[14] >> 4) != 4) return 0;
		header = (p[14] & 15) * 4;
		ip = hg_ppe_be16(p + 16);
		if (header < 20 || header > available - 14 || ip > bytes - 14 || ip < header ||
		    (hg_ppe_be16(p + 20) & 0xbfff)) return 0;
		protocol = p[23];
		transport = 14 + header;
		payload = ip - header;
	} else if (type == 0x86dd) {
		if (available < 54 || (p[14] >> 4) != 6) return 0;
		payload = hg_ppe_be16(p + 18);
		if (!payload || payload > bytes - 54) return 0;
		protocol = p[20];
		transport = 54;
	} else return 0;
	if (protocol == 6) {
		if (payload < 20 || available < transport + 20) return 0;
		header = (p[transport + 12] >> 4) * 4;
		return header >= 20 && header <= payload && available >= transport + header;
	}
	if (protocol == 17) {
		if (payload < 8 || available < transport + 8) return 0;
		return hg_ppe_be16(p + transport + 4) == payload;
	}
	return 0;
}
#endif
