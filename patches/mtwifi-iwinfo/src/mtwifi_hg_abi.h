/* Shared native-endian, fixed-width ABI for this HG MT7916 port. */
#ifndef MTWIFI_HG_ABI_H
#define MTWIFI_HG_ABI_H
#define HG_IWINFO_VERSION 1
#define HG_OID_RADIO_INFO 0x09d1
#define HG_OID_STA_INFO 0x09d2
#define HG_STA_COUNTERS 1u
#define HG_STA_RX_PHY 2u
#define HG_STA_WME 4u
struct hg_radio_info {
	unsigned int version, size;
	unsigned int auth_mode, pair_cipher, group_cipher;
	unsigned int channel, center1, center2;
};
struct hg_sta_info {
	unsigned int version, size;
	unsigned char mac[6], authorized, authenticated;
	unsigned int rx_bytes_lo, rx_bytes_hi, tx_bytes_lo, tx_bytes_hi;
	unsigned int rx_packets, tx_packets, tx_retries, tx_failed;
	unsigned int inactive_ms, rx_phy, flags, reserved;
};
_Static_assert(sizeof(unsigned int) == 4, "HG ABI requires 32-bit words");
_Static_assert(sizeof(struct hg_radio_info) == 32, "HG radio ABI");
_Static_assert(sizeof(struct hg_sta_info) == 64, "HG station ABI");
#endif
