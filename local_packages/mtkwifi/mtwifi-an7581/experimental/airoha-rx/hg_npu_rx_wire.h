/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef HG_NPU_RX_WIRE_H
#define HG_NPU_RX_WIRE_H

#define HG_NPU_RX_DONE 1u
#define HG_NPU_RX_LAST (1u << 29)
#define HG_NPU_RX_MAX_FRAGS 8u
#define HG_NPU_RX_MAX_FRAME 16384u

static inline unsigned int hg_npu_get_le32(const unsigned char *p)
{
	return (unsigned int)p[0] | (unsigned int)p[1] << 8 |
		(unsigned int)p[2] << 16 | (unsigned int)p[3] << 24;
}

/* Bound the variable RMAC groups before entering the vendor parser. Only
 * ordinary/duplicate RX data belongs here; firmware events retain their ring. */
static inline int hg_npu_rmac_validate(const unsigned char *packet,
	unsigned int length, unsigned int band)
{
	unsigned int w0, w1, w2, size, prefix = 24, type;

	if (!packet || length < 24 || length > HG_NPU_RX_MAX_FRAME || band > 1)
		return -EINVAL;
	w0 = hg_npu_get_le32(packet);
	w1 = hg_npu_get_le32(packet + 4);
	w2 = hg_npu_get_le32(packet + 8);
	type = w0 >> 27;
	if (type != 2 && type != 3)
		return -EOPNOTSUPP;
	if (((w1 >> 28) & 1) != band)
		return -EBADMSG;
	size = w0 & 0xffff;
	if (w1 & (1u << 11)) prefix += 16;
	if (w1 & (1u << 12)) prefix += 8;
	if (w1 & (1u << 13)) prefix += 8;
	if (w1 & (1u << 14)) prefix += 16;
	if (w1 & (1u << 15)) prefix += 72;
	prefix += ((w2 >> 14) & 3) * 2;
	/* Keep short control frames (ACK/CTS/BAR) on the vendor slow path.
	 * Bound variable data headers before the vendor reads addresses/QoS. */
	if (w2 & (1u << 25))
		prefix += 14;
	else {
		unsigned int frame_type, subtype, fc0, fc1, header;

		if (size > length || size < prefix + 2)
			return -EBADMSG;
		fc0 = packet[prefix];
		fc1 = packet[prefix + 1];
		frame_type = (fc0 >> 2) & 3;
		subtype = fc0 >> 4;
		if (frame_type == 1) {
			if (subtype == 8)
				header = 20; /* BAR control and starting sequence. */
			else if (subtype == 9)
				header = 28; /* Compressed BA header and bitmap. */
			else
				header = subtype == 12 || subtype == 13 ? 10 : 16;
		}
		else if (frame_type == 0)
			header = 24;
		else if (frame_type == 2) {
			header = (fc1 & 3) == 3 ? 30 : 24;
			if (subtype & 8) {
				header += 2;
				if (fc1 & 0x80)
					header += 4;
			}
		} else
			return -EOPNOTSUPP;
		prefix += header;
	}
	return size >= prefix && size <= length ? 0 : -EBADMSG;
}

/* Native words are converted from little endian by the DMA consumer. */
struct hg_npu_rx_view {
	unsigned int fragments;
	unsigned int length;
};

/* Returns 0, -EAGAIN (leave ownership unchanged), or an invalid completed
 * chain to discard. On an invalid chain fragments is the number to recycle.
 * No producer-controlled address or kernel pointer is ever followed. */
static inline int hg_npu_rx_inspect(const unsigned int *ctrl, const unsigned int *info,
	unsigned int available, unsigned int capacity, struct hg_npu_rx_view *view)
{
	unsigned int i, total, parts;

	view->fragments = view->length = 0;
	if (!available || available > HG_NPU_RX_MAX_FRAGS ||
	    !capacity || capacity > 0x3fff)
		return -EINVAL;
	if (!(ctrl[0] & HG_NPU_RX_DONE))
		return -EAGAIN;
	total = (ctrl[0] >> 15) & 0x3fff;
	/* The legacy MT7916 protocol stores total packet length, not buffer
	 * capacity, in LEN. Ordinary packets need not set LAST. */
	parts = total == ((ctrl[0] >> 1) & 0x3fff) ? 1 : (info[0] >> 29) & 7;
	if (!total || !parts || parts > available) {
		view->fragments = 1;
		return -EBADMSG;
	}
	for (i = 0; i < parts; i++) {
		unsigned int len, declared;

		if (!(ctrl[i] & HG_NPU_RX_DONE)) {
			view->fragments = view->length = 0;
			return -EAGAIN;
		}
		view->fragments = i + 1;
		len = (ctrl[i] >> 1) & 0x3fff;
		declared = (ctrl[i] >> 15) & 0x3fff;
		if (!len || len > capacity || declared != total ||
		    len > total - view->length)
			return -EBADMSG;
		if (parts > 1 && (((info[i] >> 26) & 7) != i + 1 ||
		    ((info[i] >> 29) & 7) != parts ||
		    !!(ctrl[i] & HG_NPU_RX_LAST) != (i + 1 == parts)))
			return -EBADMSG;
		view->length += len;
	}
	return view->length == total ? 0 : -EBADMSG;
}
#endif
