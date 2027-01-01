#include <inttypes.h>
#include <stddef.h>
#include <limits.h>
#include "iwinfo.h"
#include "iwinfo_wext.h"
#include "mtwifi.h"

#include "iwinfo_mtk_ccode.c"

static inline int mtk_ioctl(const char *ifname, int cmd, struct iwreq *wrq)
{
	strncpy(wrq->ifr_name, ifname, IFNAMSIZ);
	return iwinfo_ioctl(cmd, wrq);
}

static int mtk_dev2phy(const char *devname, char *phy, size_t len)
{
	struct uci_section *s;
	const char *value;
	int ret = -1;

	if (!devname || !phy || !len)
		return -1;

	if (strstr(devname,"ra") || strstr(devname,"apcli")) {
		snprintf(phy, len, "%s", devname);
		return 0;
	}

	s = iwinfo_uci_get_radio(devname, "mtwifi");
	if (s) {
		value = uci_lookup_option_string(uci_ctx, s, "phy");
		if (value && value[0]) {
			snprintf(phy, len, "%s", value);
			ret = 0;
		}
	}

	iwinfo_uci_free();

	return ret;
}

static int mtk_probe(const char *dev)
{
	const char *phy = NULL;
	struct uci_section *s;

	if (strstr(dev,"ra") || strstr(dev,"apcli"))
		return true;

	s = iwinfo_uci_get_radio(dev, "mtwifi");
	if (!s)
		goto out;

	phy = uci_lookup_option_string(uci_ctx, s, "phy");
	if (phy) {
		iwinfo_uci_free();
		return true;
	}

out:
	iwinfo_uci_free();
	return false;
}

static void mtk_close(void)
{
	iwinfo_close();
}

static int mtk_is_ifup(const char *ifname)
{
	struct ifreq ifr;

	strncpy(ifr.ifr_name, ifname, IFNAMSIZ - 1);

	if (iwinfo_ioctl(SIOCGIFFLAGS, &ifr) >= 0)
	{
		if (ifr.ifr_flags & IFF_UP)
			return 1;
	}

	return 0;
}

static int mtk_get_band(const char *dev)
{
	struct iwreq wrq;
	char ifname[IFNAMSIZ];
	int chband;
	struct uci_section *radio;
	const char *band;

	/* get band base on ioctl */
	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if (!mtk_is_ifup(ifname))
		return -1;

	wrq.u.data.length = sizeof(chband);
	wrq.u.data.pointer = &chband;
	wrq.u.data.flags = OID_GET_WIRELESS_BAND;

	if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) >= 0)
		return chband;

	/* Some MT7916 builds expose standard WEXT channel queries but do not
	 * implement the vendor band ioctl. Use the radio's configured band. */
	radio = iwinfo_uci_get_radio(dev, "mtwifi");
	if (radio) {
		band = uci_lookup_option_string(uci_ctx, radio, "band");
		chband = band && !strcmp(band, "2g") ? MTK_CH_BAND_24G :
			 band && !strcmp(band, "5g") ? MTK_CH_BAND_5G :
			 band && !strcmp(band, "6g") ? MTK_CH_BAND_6G : -1;
		iwinfo_uci_free();
		return chband;
	}

	return -1;
}

static int mtk_channel2freq(int channel, enum MTK_CH_BAND band)
{
	if (channel < 1)
		return 0;

	if (band == MTK_CH_BAND_24G)
	{
		if (channel == 14)
			return 2484;
		else if (channel < 14)
			return (channel * 5) + 2407;
	}
	else if (band == MTK_CH_BAND_5G)
	{
		if (channel >= 182 && channel <= 196)
			return (channel * 5) + 4000;
		else
			return (channel * 5) + 5000;
	}
	else if (band == MTK_CH_BAND_6G)
	{
		if (channel == 2)
			return 5935;
		if (channel <= 233)
			return (channel * 5) + 5950;
	}

	return 0;
}

static int mtk_get_mode(const char *dev, int *buf)
{
	struct iwreq wrq;
	char ifname[IFNAMSIZ];

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if(mtk_ioctl(ifname, SIOCGIWMODE, &wrq) >= 0)
	{
		switch(wrq.u.mode)
		{
			case 1:
				*buf = IWINFO_OPMODE_ADHOC;
				break;

			case 2:
				*buf = IWINFO_OPMODE_CLIENT;
				break;

			case 3:
				*buf = IWINFO_OPMODE_MASTER;
				break;

			case 6:
				*buf = IWINFO_OPMODE_MONITOR;
				break;

			default:
				*buf = IWINFO_OPMODE_UNKNOWN;
				break;
		}

		return 0;
	}

	return -1;
}

static int mtk_get_ssid(const char *dev, char *buf)
{
	struct iwreq wrq = {};
	char ifname[IFNAMSIZ];

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	wrq.u.essid.pointer = buf;
	wrq.u.essid.length  = IW_ESSID_MAX_SIZE;

	if(mtk_ioctl(ifname, SIOCGIWESSID, &wrq) >= 0)
		return 0;

	return -1;
}

static int mtk_get_bssid(const char *dev, char *buf)
{
	struct iwreq wrq;
	char ifname[IFNAMSIZ];

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if(mtk_ioctl(ifname, SIOCGIWAP, &wrq) >= 0)
	{
		sprintf(buf, "%02X:%02X:%02X:%02X:%02X:%02X",
			(uint8_t)wrq.u.ap_addr.sa_data[0], (uint8_t)wrq.u.ap_addr.sa_data[1],
			(uint8_t)wrq.u.ap_addr.sa_data[2], (uint8_t)wrq.u.ap_addr.sa_data[3],
			(uint8_t)wrq.u.ap_addr.sa_data[4], (uint8_t)wrq.u.ap_addr.sa_data[5]);

		return 0;
	}

	return -1;
}

static int mtk_get_bitrate(const char *dev, int *buf)
{
	struct iwreq wrq = {};
	char ifname[IFNAMSIZ];

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if(mtk_ioctl(ifname, SIOCGIWRATE, &wrq) >= 0)
	{
		/* WEXT carries bps in a signed 32-bit slot. The vendor
		 * stores an unsigned rate there (2401 Mbps wraps negative). */
		*buf = (uint32_t)wrq.u.bitrate.value / 1000;
		return 0;
	}

	return -1;
}

static int mtk_get_channel(const char *dev, int *buf)
{
	struct iwreq wrq;
	char ifname[IFNAMSIZ];

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if (mtk_ioctl(ifname, SIOCGIWFREQ, &wrq) >= 0)
	{
		*buf = wrq.u.freq.m;
		return 0;
	}

	return -1;
}

static int mtk_get_radio_info(const char *dev, struct hg_radio_info *info)
{
	struct iwreq wrq = {};
	char ifname[IFNAMSIZ];

	memset(info, 0, sizeof(*info));
	info->version = HG_IWINFO_VERSION;
	info->size = sizeof(*info);
	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;
	wrq.u.data.pointer = info;
	wrq.u.data.length = sizeof(*info);
	wrq.u.data.flags = HG_OID_RADIO_INFO;
	if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) < 0 ||
	    wrq.u.data.length != sizeof(*info) ||
	    info->version != HG_IWINFO_VERSION || info->size != sizeof(*info))
		return -1;
	return 0;
}

static int mtk_get_center_chan1(const char *dev, int *buf)
{
	struct hg_radio_info info;
	if (mtk_get_radio_info(dev, &info))
		return -1;
	*buf = info.center1;
	return 0;
}

static int mtk_get_center_chan2(const char *dev, int *buf)
{
	struct hg_radio_info info;
	if (mtk_get_radio_info(dev, &info))
		return -1;
	*buf = info.center2;
	return 0;
}

static int mtk_get_frequency(const char *dev, int *buf)
{
	int channel, band, freq;

	band = mtk_get_band(dev);
	if (band < 0)
		return -1;

	if (mtk_get_channel(dev, &channel) < 0)
		return -1;

	freq = mtk_channel2freq(channel, band);
	if (freq)
		*buf = freq;

	return 0;
}

static int mtk_get_txpower(const char *dev, int *buf)
{
	struct iwreq wrq = {};
	char ifname[IFNAMSIZ];

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	wrq.u.txpower.flags = 0;

	if(mtk_ioctl(ifname, SIOCGIWTXPOW, &wrq) >= 0)
	{
		*buf = wrq.u.txpower.value;
		return 0;
	}

	return -1;
}

static int mtk_get_signal(const char *dev, int *buf)
{
	/* AP transmit power is not a received signal measurement. Per-client
	 * RSSI is reported by the association table when the private ioctl works. */
	return -1;
}

static int mtk_get_noise(const char *dev, int *buf)
{
	return -1;
}

static int mtk_get_quality(const char *dev, int *buf)
{
	*buf = 100;
	return 0;
}

static int mtk_get_quality_max(const char *dev, int *buf)
{
	*buf = 100;
	return 0;
}

static void fill_rate_info(HTTRANSMIT_SETTING HTSetting, struct iwinfo_rate_entry *re,
	unsigned int mcs, unsigned int nss)
{
	unsigned long DataRate = 0;

	if (HTSetting.field.MODE >= MODE_HTMIX && HTSetting.field.MODE < MODE_HE)
	{
		if (HTSetting.field.ShortGI)
			re->is_short_gi = 1;
	}

	if (HTSetting.field.MODE >= MODE_HTMIX && HTSetting.field.MODE <= MODE_HTGREENFIELD)
		re->is_ht = 1;
	else if (HTSetting.field.MODE == MODE_VHT)
		re->is_vht = 1;
	else if (HTSetting.field.MODE >= MODE_HE)
		re->is_he = 1;

	if (HTSetting.field.MODE >= MODE_HE)
		re->he_gi = HTSetting.field.ShortGI;

	if (HTSetting.field.BW == BW_20)
		re->mhz = 20;
	else if (HTSetting.field.BW == BW_40)
		re->mhz = 40;
	else if (HTSetting.field.BW == BW_80)
		re->mhz = 80;
	else if (HTSetting.field.BW == BW_160)
		re->mhz = 160;

	re->is_40mhz = (re->mhz == 40);

	if (HTSetting.field.MODE >= MODE_HE) {
		get_rate_he((mcs & 0xf), HTSetting.field.BW, nss, 0, &DataRate);
		if (HTSetting.field.ShortGI == 1)
			DataRate = (DataRate * 967) >> 10;
		else if (HTSetting.field.ShortGI == 2)
			DataRate = (DataRate * 870) >> 10;
	} else {
		getRate(HTSetting, &DataRate);
	}
	re->rate = (uint32_t)(DataRate * 1000);
}

static void mtk_parse_rateinfo(RT_802_11_MAC_ENTRY *pe, 
	struct iwinfo_rate_entry *rx_rate, struct iwinfo_rate_entry *tx_rate)
{
	HTTRANSMIT_SETTING TxRate;
	HTTRANSMIT_SETTING RxRate;

	unsigned int mcs = 0;
	unsigned int nss = 0;

	unsigned int mcs_r = 0;
	unsigned int nss_r = 0;

	TxRate.word = pe->TxRate.word;
	RxRate.word = pe->LastRxRate;

	mcs = TxRate.field.MCS;
	mcs_r = RxRate.field.MCS;

	if (TxRate.field.MODE >= MODE_VHT) {
		nss = ((mcs & (0x3 << 4)) >> 4) + 1;
		mcs = mcs & 0xF;
		tx_rate->nss = nss;
	} else {
		mcs = mcs & 0x3f;
		tx_rate->nss = 1;
	}
	tx_rate->mcs = mcs;

	if (RxRate.field.MODE >= MODE_VHT) {
		nss_r = (((mcs_r & (0x3 << 4)) >> 4) + 1) / (RxRate.field.STBC + 1);
		mcs_r = mcs_r & 0xF;
		rx_rate->nss = nss_r;
	} else {
		rx_rate->nss = 1;
		if (RxRate.field.MODE >= MODE_HTMIX) {
			mcs_r = mcs_r & 0x3f;
		} else if (RxRate.field.MODE == MODE_OFDM) {
			mcs_r = mcs_r & 0xf;
			RxRate.field.MCS = mcs_r;
		} else if (RxRate.field.MODE == MODE_CCK) {
			mcs_r = cck_to_mcs(mcs_r & 0x7);
			RxRate.field.MCS = mcs_r;
		}
	}
	rx_rate->mcs = mcs_r;

	fill_rate_info(TxRate, tx_rate, mcs, nss);
	/* A zero last-RX word means the driver has no RX rate sample. */
	if (RxRate.word)
		fill_rate_info(RxRate, rx_rate, mcs_r, nss_r);
}

static int mtk_get_rx_rate(const char *ifname, const uint8_t *mac,
	struct iwinfo_rate_entry *rate)
{
	struct iwreq wrq = {};
	struct mtk_sta_rates rates = {};

	/* Firmware offload bypasses the host LastRxRate cache. TR-181 queries
	 * the actual station's firmware rate instead; never use radio-wide
	 * "last RX" statistics for a per-client value. This API has no RX
	 * bandwidth/MCS/GI metadata, so leave those fields unavailable. */
	memcpy(rates.mac, mac, sizeof(rates.mac));
	wrq.u.data.pointer = &rates;
	wrq.u.data.length = sizeof(rates);
	wrq.u.data.flags = OID_802_11_STA_RATES;
	if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) < 0 ||
	    wrq.u.data.length != sizeof(rates) || !rates.valid ||
	    memcmp(rates.mac, mac, sizeof(rates.mac)) ||
	    !rates.rx_rate || rates.rx_rate > UINT32_MAX / 1000)
		return -1;

	rate->rate = rates.rx_rate * 1000;
	return 0;
}

static int mtk_decode_rx_phy(uint32_t phy, struct iwinfo_rate_entry *rate)
{
	HTTRANSMIT_SETTING setting = {};
	unsigned int mode = (phy >> 16) & 0xf, gi = (phy >> 14) & 3;
	unsigned int mcs = (phy >> 8) & 0x3f, bw = (phy >> 5) & 7;
	unsigned int stbc = (phy >> 4) & 1, nss = (phy & 7) + 1;
	unsigned long mbps = 0;

	if (mode > MODE_HE_MU || bw > BW_160 || gi > 2)
		return -1;
	if (mode >= MODE_VHT) {
		if (stbc)
			nss /= 2;
		if (!nss || nss > 4 || (mode == MODE_VHT && mcs > 9) ||
		    (mode >= MODE_HE && ((mcs & 0x20) || (mcs & 0xf) > 11)))
			return -1;
	} else if (mode >= MODE_HTMIX) {
		if (mcs > 32 || bw > BW_40 || gi > 1)
			return -1;
		nss = mcs == 32 ? 1 : mcs / 8 + 1;
	} else {
		if (gi > 1 || (mode == MODE_CCK && (mcs > 7 || mcs == 4)) ||
		    (mode == MODE_OFDM && mcs > 15))
			return -1;
		nss = 1;
	}
	memset(rate, 0, sizeof(*rate));
	setting.field.MODE = mode >= MODE_HE ? MODE_HE : mode;
	setting.field.BW = bw;
	setting.field.ShortGI = gi != 0;
	setting.field.STBC = stbc;
	setting.field.MCS = mode >= MODE_VHT ? ((nss - 1) << 4) | (mcs & 0xf) : mcs;
	rate->mcs = mode >= MODE_VHT ? mcs & 0xf : mode == MODE_CCK ? cck_to_mcs(mcs) : mcs;
	rate->nss = nss;
	fill_rate_info(setting, rate, rate->mcs, nss);
	if (mode >= MODE_HE) {
		get_rate_he(mcs & 0xf, bw, nss, !!(mcs & 0x10), &mbps);
		if (gi == 1)
			mbps = (mbps * 967) >> 10;
		else if (gi == 2)
			mbps = (mbps * 870) >> 10;
		rate->rate = mbps * 1000;
		rate->he_gi = gi;
		rate->he_dcm = !!(mcs & 0x10);
	} else if (mode == MODE_CCK) {
		static const uint32_t cck[] = { 1000, 2000, 5500, 11000 };
		rate->rate = cck[cck_to_mcs(mcs) & 3];
	}
	return 0;
}

static int mtk_update_sta_info(const char *ifname, struct iwinfo_assoclist_entry *e)
{
	struct iwreq wrq = {};
	struct hg_sta_info info = { .version = HG_IWINFO_VERSION, .size = sizeof(info) };

	memcpy(info.mac, e->mac, sizeof(info.mac));
	wrq.u.data.pointer = &info;
	wrq.u.data.length = sizeof(info);
	wrq.u.data.flags = HG_OID_STA_INFO;
	if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) < 0 ||
	    wrq.u.data.length != sizeof(info) || info.version != HG_IWINFO_VERSION ||
	    info.size != sizeof(info) || memcmp(info.mac, e->mac, sizeof(info.mac)) ||
	    info.authorized > 1 || info.authenticated > 1)
		return -1;

	e->is_authorized = info.authorized;
	e->is_authenticated = info.authenticated;
	e->is_wme = !!(info.flags & HG_STA_WME);
	e->inactive = info.inactive_ms;
	if (info.flags & HG_STA_COUNTERS) {
		e->rx_bytes = ((uint64_t)info.rx_bytes_hi << 32) | info.rx_bytes_lo;
		e->tx_bytes = ((uint64_t)info.tx_bytes_hi << 32) | info.tx_bytes_lo;
		e->rx_packets = info.rx_packets;
		e->tx_packets = info.tx_packets;
		e->tx_retries = info.tx_retries;
		e->tx_failed = info.tx_failed;
	}
	if (info.flags & HG_STA_RX_PHY)
		mtk_decode_rx_phy(info.rx_phy, &e->rx_rate);
	return 0;
}

static int mtk_get_assoclist(const char *dev, char *buf, int *len)
{
	struct iwreq wrq = {};
	RT_802_11_MAC_TABLE *table;
	int i, chain;
	char ifname[IFNAMSIZ];

	/* iwinfo list lengths are output-only; callers may pass zero or an
	 * uninitialized value. Their buffers have IWINFO_BUFSIZE bytes. */
	*len = 0;
	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	/* Leave room for vendor builds with a larger station table as well. */
	table = calloc(1, UINT16_MAX);
	if (!table)
		return -1;

	wrq.u.data.pointer = (caddr_t)table;
	wrq.u.data.length  = UINT16_MAX;

	if (mtk_ioctl(ifname, RTPRIV_IOCTL_GET_MAC_TABLE_STRUCT, &wrq) < 0) {
		free(table);
		return -1;
	}
	if (wrq.u.data.length < offsetof(RT_802_11_MAC_TABLE, Entry) ||
	    table->Num > sizeof(table->Entry) / sizeof(table->Entry[0]) ||
	    table->Num > (wrq.u.data.length - offsetof(RT_802_11_MAC_TABLE, Entry)) /
	                 sizeof(table->Entry[0])) {
		free(table);
		return -1;
	}

	*len = 0;

	for (i = 0; i < table->Num; i++) {
		RT_802_11_MAC_ENTRY *pe = &(table->Entry[i]);
		struct iwinfo_assoclist_entry *e = (struct iwinfo_assoclist_entry *)buf + i;

		const signed char rssi[] = { pe->AvgRssi0, pe->AvgRssi1,
		                             pe->AvgRssi2, pe->AvgRssi3 };

		if (*len + sizeof(*e) > IWINFO_BUFSIZE)
			break;
		memset(e, 0, sizeof(*e));
		memcpy(e->mac, pe->Addr, 6);
		/* Report the strongest valid receive chain; zero is unavailable. */
		for (chain = 0; chain < ARRAY_SIZE(rssi); chain++)
			if (rssi[chain] < 0 && rssi[chain] > -127 &&
			    (!e->signal || rssi[chain] > e->signal))
				e->signal = rssi[chain];
		e->signal_avg = e->signal;
		e->connected_time = pe->ConnectedTime;
		mtk_parse_rateinfo(pe, &e->rx_rate, &e->tx_rate);
		mtk_update_sta_info(ifname, e);
		if (!e->rx_rate.rate)
			mtk_get_rx_rate(ifname, e->mac, &e->rx_rate);

		*len += sizeof(struct iwinfo_assoclist_entry);
	}

	free(table);
	return 0;
}

static int mtk_get_survey(const char *dev, char *buf, int *len)
{
	/* No trustworthy cumulative channel-time source is exported yet. */
	*len = 0;
	return -1;
}

static int mtk_get_txpwrlist(const char *dev, char *buf, int *len)
{
	*len = 0;
	return -1;
}

static int mtk_get_scanlist_dump(const char *ifname, int index, char *data, size_t len)
{
	struct iwreq wrq = {};

	snprintf(data, len, "%d", index);

	wrq.u.data.pointer = data;
	wrq.u.data.length = len;
	wrq.u.data.flags = GET_MAC_TABLE_STRUCT_FLAG_RAW_SSID;

	return mtk_ioctl(ifname, RTPRIV_IOCTL_GSITESURVEY, &wrq);
}

enum {
	SCAN_DATA_CH,
	SCAN_DATA_SSID,
	SCAN_DATA_BSSID,
	SCAN_DATA_SECURITY,
	SCAN_DATA_RSSI,
	SCAN_DATA_SIG,
	SCAN_DATA_NT,
	SCAN_DATA_SSID_LEN,
	SCAN_DATA_MAX
};

static int mtk_scan_number(const char *row, size_t rowlen, int start, int end, int *value)
{
	char cell[32], *tail;
	long parsed;
	size_t n;

	if (start < 0 || end <= start || (size_t)end > rowlen)
		return -1;
	n = end - start;
	if (n >= sizeof(cell))
		return -1;
	memcpy(cell, row + start, n);
	cell[n] = 0;
	errno = 0;
	parsed = strtol(cell, &tail, 10);
	if (errno || tail == cell || parsed < INT_MIN || parsed > INT_MAX)
		return -1;
	while (isspace((unsigned char)*tail))
		tail++;
	if (*tail)
		return -1;
	*value = parsed;
	return 0;
}

static int mtk_parse_scan_page(char *data, char *buf, int *len, int *next, int *total, int band)
{
	static const char *const columns[] = {
		"Ch ", "SSID ", "BSSID ", "Security ", "Rssi", "Siganl", "NT", "SSID_Len"
	};
	char *save, *line, *header, *found;
	int offsets[SCAN_DATA_MAX], last = -1;

	if (*len < 0 || *len > IWINFO_BUFSIZE)
		return -1;
	line = strtok_r(data, "\n", &save);
	if (!line)
		return -1;
	if (!strncmp(line, "No BssInfo", 10)) {
		*next = *total = 0;
		return 0;
	}
	if (strncmp(line, "Total=", 6))
		return -1;
	if (mtk_scan_number(line, strlen(line), 6, strlen(line), total) || *total < 0 || *total > 4096)
		return -1;
	if (!*total) {
		*next = 0;
		return 0;
	}
	header = strtok_r(NULL, "\n", &save);
	if (!header)
		return -1;
	for (int i = 0; i < SCAN_DATA_MAX; i++) {
		found = strstr(header, columns[i]);
		if (!found)
			return -1;
		offsets[i] = found - header;
		if (i && offsets[i] <= offsets[i - 1])
			return -1;
	}
	while ((line = strtok_r(NULL, "\n", &save))) {
		struct iwinfo_scanlist_entry entry = {};
		struct iwinfo_crypto_entry *crypto = &entry.crypto;
		unsigned int mac[6];
		int index, channel, rssi, quality, ssid_len, security_len;
		size_t rowlen = strlen(line);
		char security[64];

		if (mtk_scan_number(line, rowlen, 0, offsets[SCAN_DATA_CH], &index) ||
		    index < *next || index >= *total || index <= last)
			return -1;
		last = index;
		if (rowlen < (size_t)offsets[SCAN_DATA_SSID_LEN] + 1 ||
		    mtk_scan_number(line, rowlen, offsets[SCAN_DATA_CH], offsets[SCAN_DATA_SSID], &channel) ||
		    mtk_scan_number(line, rowlen, offsets[SCAN_DATA_RSSI], offsets[SCAN_DATA_SIG], &rssi) ||
		    mtk_scan_number(line, rowlen, offsets[SCAN_DATA_SIG], offsets[SCAN_DATA_SIG] + 9, &quality))
			return -1;
		/* The final SSID length may be followed by WPS/other optional columns. */
		if (mtk_scan_number(line, rowlen, offsets[SCAN_DATA_SSID_LEN],
		    offsets[SCAN_DATA_SSID_LEN] + 8, &ssid_len) ||
		    ssid_len < 0 || ssid_len > IWINFO_ESSID_MAX_SIZE ||
		    offsets[SCAN_DATA_SSID] + ssid_len > offsets[SCAN_DATA_BSSID] ||
		    channel < 1 || channel > 233 || rssi < -127 || rssi > 0 || quality < 0 || quality > 100)
			return -1;
		if (strncmp(line + offsets[SCAN_DATA_NT], "In", 2))
			continue;
		if (sscanf(line + offsets[SCAN_DATA_BSSID], "%2x:%2x:%2x:%2x:%2x:%2x",
		    &mac[0], &mac[1], &mac[2], &mac[3], &mac[4], &mac[5]) != 6)
			return -1;
		security_len = offsets[SCAN_DATA_RSSI] - offsets[SCAN_DATA_SECURITY];
		if (security_len <= 0 || security_len >= sizeof(security))
			return -1;
		memcpy(security, line + offsets[SCAN_DATA_SECURITY], security_len);
		security[security_len] = 0;
		crypto->enabled = !strstr(security, "OPEN") || strstr(security, "OWE");
		crypto->auth_algs = IWINFO_AUTH_OPEN;
		if (strstr(security, "WPA2")) crypto->wpa_version |= 2;
		if (strstr(security, "WPA3") || strstr(security, "SAE") || strstr(security, "OWE")) crypto->wpa_version |= 4;
		if (strstr(security, "WPAPSK") || strstr(security, "WPA/")) crypto->wpa_version |= 1;
		if (strstr(security, "PSK") && (!strstr(security, "WPA3PSK") || strstr(security, "WPA2PSK"))) crypto->auth_suites |= IWINFO_KMGMT_PSK;
		if (strstr(security, "SAE") || strstr(security, "WPA3PSK")) crypto->auth_suites |= IWINFO_KMGMT_SAE;
		if (strstr(security, "OWE")) crypto->auth_suites |= IWINFO_KMGMT_OWE;
		if (crypto->wpa_version && !crypto->auth_suites) crypto->auth_suites = IWINFO_KMGMT_8021x;
		if (strstr(security, "CCMP256")) crypto->pair_ciphers |= IWINFO_CIPHER_CCMP256;
		else if (strstr(security, "AES") || strstr(security, "CCMP")) crypto->pair_ciphers |= IWINFO_CIPHER_CCMP;
		if (strstr(security, "TKIP")) crypto->pair_ciphers |= IWINFO_CIPHER_TKIP;
		if (strstr(security, "GCMP256")) crypto->pair_ciphers |= IWINFO_CIPHER_GCMP256;
		else if (strstr(security, "GCMP")) crypto->pair_ciphers |= IWINFO_CIPHER_GCMP;
		entry.mode = IWINFO_OPMODE_MASTER;
		entry.band = band == MTK_CH_BAND_24G ? IWINFO_BAND_24 : band == MTK_CH_BAND_5G ? IWINFO_BAND_5 : IWINFO_BAND_6;
		entry.channel = channel;
		entry.mhz = mtk_channel2freq(channel, band);
		entry.signal = (uint8_t)(int8_t)rssi;
		entry.quality = quality;
		entry.quality_max = 100;
		memcpy(entry.ssid, line + offsets[SCAN_DATA_SSID], ssid_len);
		for (int i = 0; i < 6; i++) entry.mac[i] = mac[i];
		if (*len + sizeof(entry) > IWINFO_BUFSIZE) {
			*next = *total;
			return 0;
		}
		memcpy(buf + *len, &entry, sizeof(entry));
		*len += sizeof(entry);
	}
	if (last < *next)
		return -1;
	*next = last + 1;
	return 0;
}

static int mtk_get_scanlist(const char *dev, char *buf, int *len)
{
	char ifname[IFNAMSIZ], request[] = "SiteSurvey=";
	struct iwreq wrq = {};
	char *data;
	int next = 0, total = 1, band, result = -1;

	*len = 0;
	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0 || (band = mtk_get_band(dev)) < 0)
		return -1;
	wrq.u.data.pointer = request;
	wrq.u.data.length = sizeof(request);
	if (mtk_ioctl(ifname, RTPRIV_IOCTL_SET, &wrq) < 0)
		return -1;
	data = calloc(1, 5001);
	if (!data)
		return -1;
	sleep(5);
	while (next < total) {
		int previous = next;
		memset(data, 0, 5001);
		if (mtk_get_scanlist_dump(ifname, next, data, 5000) ||
		    mtk_parse_scan_page(data, buf, len, &next, &total, band) ||
		    (next < total && next <= previous))
			goto out;
	}
	result = 0;
out:
	if (result)
		*len = 0;
	free(data);
	return result;
}

static int mtk_get_freqlist(const char *dev, char *buf, int *len)
{
	struct iwreq wrq = {};
	struct channel_list_basic ch_list = {};
	struct iwinfo_freqlist_entry entry = {};
	char ifname[IFNAMSIZ];
	int i, bl;
	int band;

	*len = 0;
	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if (!mtk_is_ifup(ifname))
		return -1;

	band = mtk_get_band(dev);
	if (band < 0)
		return -1;

	wrq.u.data.length = sizeof(ch_list);
	wrq.u.data.pointer = &ch_list;
	wrq.u.data.flags = OID_GET_CHANNEL_LIST;

	if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) >= 0)
	{
		if (wrq.u.data.length != sizeof(ch_list) ||
		    ch_list.ChListNum > ARRAY_SIZE(ch_list.ChList) ||
		    ch_list.ChListNum > IWINFO_BUFSIZE / sizeof(entry))
			return -1;
		entry.band = band == MTK_CH_BAND_24G ? IWINFO_BAND_24 :
		             band == MTK_CH_BAND_5G ? IWINFO_BAND_5 : IWINFO_BAND_6;
		bl = 0;
		for (i = 0; i < ch_list.ChListNum; i++)
		{
			entry.channel = ch_list.ChList[i].channel;
			entry.mhz = mtk_channel2freq(ch_list.ChList[i].channel, band);
			entry.restricted = 0;

			//printf("channel=%d, mhz=%d\n", entry.channel, entry.mhz);

			memcpy(&buf[bl], &entry, sizeof(struct iwinfo_freqlist_entry));
			bl += sizeof(struct iwinfo_freqlist_entry);
		}

		*len = bl;
		return 0;
	}

	return -1;
}

static int mtk_get_country(const char *dev, char *buf)
{
	char ifname[IFNAMSIZ];
	char data[4] = {0};
	struct iwreq wrq;

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	wrq.u.data.length = sizeof(data);
	wrq.u.data.pointer = &data;
	wrq.u.data.flags = OID_802_11_COUNTRYCODE;

	if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) >= 0)
	{
		memcpy(buf, data, 2);
		return 0;
	}
	return -1;
}

static int mtk_get_countrylist(const char *dev, char *buf, int *len)
{
	int count = sizeof(mtk_country_codes)/sizeof(mtk_country_codes[0]);
	struct iwinfo_country_entry *c = (struct iwinfo_country_entry *)buf;

	for (int i=0; i<count; i++) {
		c->iso3166 = mtk_country_codes[i][0]<<8 | mtk_country_codes[i][1];
		snprintf(c->ccode, sizeof(c->ccode), "%s", mtk_country_codes[i]);
		c++;
	}

	*len = (count * sizeof(struct iwinfo_country_entry));
	return 0;
}

static int mtk_get_hwmodelist(const char *dev, int *buf)
{
	struct iwinfo_freqlist_entry *e = NULL;
	struct uci_section *s;
	const char* band = NULL;
	int chband;

	*buf = 0;

	/* get hwmode base on uci band config */
	s = iwinfo_uci_get_radio(dev, "mtwifi");
	if (!s)
		goto uciout;
	
	band = uci_lookup_option_string(uci_ctx, s, "band");

	if (band) {
		if (!strcmp(band,"2g"))
			*buf = (IWINFO_80211_N | IWINFO_80211_AX);
		else if (!strcmp(band,"5g"))
			*buf = (IWINFO_80211_AC | IWINFO_80211_AX);
		else if (!strcmp(band,"6g"))
			*buf = IWINFO_80211_AX;

		iwinfo_uci_free();
		return 0;
	}

uciout:
	iwinfo_uci_free();

	chband = mtk_get_band(dev);
	if (chband < 0)
		return -1;

	switch (chband)
	{
		case MTK_CH_BAND_24G: *buf = (IWINFO_80211_N | IWINFO_80211_AX); break;
		case MTK_CH_BAND_5G: *buf = (IWINFO_80211_AC | IWINFO_80211_AX); break;
		case MTK_CH_BAND_6G: *buf = IWINFO_80211_AX; break;
	}

	return 0;
}

static int mtk_get_htmodelist(const char *dev, int *buf)
{
	struct iwinfo_freqlist_entry *e = NULL;
	struct uci_section *s;
	const char* band = NULL;
	int chband;

	*buf = 0;

	/* get htmode base on uci band config */
	s = iwinfo_uci_get_radio(dev, "mtwifi");
	if (!s)
		goto uciout;
	
	band = uci_lookup_option_string(uci_ctx, s, "band");

	if (band) {
		if (!strcmp(band,"2g"))
			*buf = (IWINFO_HTMODE_HT20 | IWINFO_HTMODE_HT40 | IWINFO_HTMODE_HE20 | IWINFO_HTMODE_HE40);
		else if (!strcmp(band,"5g"))
			*buf = (IWINFO_HTMODE_VHT20 | IWINFO_HTMODE_VHT40 | IWINFO_HTMODE_VHT80 | IWINFO_HTMODE_VHT160
			| IWINFO_HTMODE_HE20 | IWINFO_HTMODE_HE40 | IWINFO_HTMODE_HE80 | IWINFO_HTMODE_HE160);
		else if (!strcmp(band,"6g"))
			*buf = (IWINFO_HTMODE_HE20 | IWINFO_HTMODE_HE40 | IWINFO_HTMODE_HE80 | IWINFO_HTMODE_HE160);

		iwinfo_uci_free();
		return 0;
	}

uciout:
	iwinfo_uci_free();

	chband = mtk_get_band(dev);
	if (chband < 0)
		return -1;

	switch (chband)
	{
		case MTK_CH_BAND_24G:
			*buf = (IWINFO_HTMODE_HT20 | IWINFO_HTMODE_HT40 | IWINFO_HTMODE_HE20 | IWINFO_HTMODE_HE40);
			break;
		case MTK_CH_BAND_5G:
			*buf = (IWINFO_HTMODE_VHT20 | IWINFO_HTMODE_VHT40 | IWINFO_HTMODE_VHT80 | IWINFO_HTMODE_VHT160
			| IWINFO_HTMODE_HE20 | IWINFO_HTMODE_HE40 | IWINFO_HTMODE_HE80 | IWINFO_HTMODE_HE160);
			break;
		case MTK_CH_BAND_6G:
			*buf = (IWINFO_HTMODE_HE20 | IWINFO_HTMODE_HE40 | IWINFO_HTMODE_HE80 | IWINFO_HTMODE_HE160);
			break;
	}

	return 0;
}

static int mtk_get_htmode(const char *dev, int *buf)
{
	char ifname[IFNAMSIZ];
	struct iwreq wrq;
	unsigned char bw = 0;
	unsigned long wmode = 0;

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if (!mtk_is_ifup(ifname))
		return -1;

	wrq.u.data.length = sizeof(bw);
	wrq.u.data.pointer = &bw;
	wrq.u.data.flags = OID_802_11_BW;

	if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) >= 0)
	{
		wrq.u.data.length = sizeof(wmode);
		wrq.u.data.pointer = &wmode;
		wrq.u.data.flags = RT_OID_802_11_PHY_MODE;

		if (mtk_ioctl(ifname, RT_PRIV_IOCTL, &wrq) >= 0)
		{
			if (WMODE_CAP_AX(wmode)) {
				switch (bw) {
					case BW_20: *buf = IWINFO_HTMODE_HE20; break;
					case BW_40: *buf = IWINFO_HTMODE_HE40; break;
					case BW_80: *buf = IWINFO_HTMODE_HE80; break;
					case BW_8080: *buf = IWINFO_HTMODE_HE80_80; break;
					case BW_160: *buf = IWINFO_HTMODE_HE160; break;
				}
			} else if (WMODE_CAP_AC(wmode)) {
				switch (bw) {
					case BW_20: *buf = IWINFO_HTMODE_VHT20; break;
					case BW_40: *buf = IWINFO_HTMODE_VHT40; break;
					case BW_80: *buf = IWINFO_HTMODE_VHT80; break;
					case BW_8080: *buf = IWINFO_HTMODE_VHT80_80; break;
					case BW_160: *buf = IWINFO_HTMODE_VHT160; break;
				}
			} else if (WMODE_CAP_N(wmode)) {
				switch (bw) {
					case BW_20: *buf = IWINFO_HTMODE_HT20; break;
					case BW_40: *buf = IWINFO_HTMODE_HT40; break;
				}
			} else {
				*buf = IWINFO_HTMODE_NOHT;
			}
			return 0;
		}
	}

	return -1;
}

static unsigned int mtk_cipher_mask(unsigned int cipher)
{
	static const struct { unsigned int vendor, iwinfo; } map[] = {
		{ SEC_CIPHER_NONE, IWINFO_CIPHER_NONE },
		{ SEC_CIPHER_WEP40, IWINFO_CIPHER_WEP40 },
		{ SEC_CIPHER_WEP104, IWINFO_CIPHER_WEP104 },
		{ SEC_CIPHER_TKIP, IWINFO_CIPHER_TKIP },
		{ SEC_CIPHER_CCMP128, IWINFO_CIPHER_CCMP },
		{ SEC_CIPHER_GCMP128, IWINFO_CIPHER_GCMP },
		{ SEC_CIPHER_CCMP256, IWINFO_CIPHER_CCMP256 },
		{ SEC_CIPHER_GCMP256, IWINFO_CIPHER_GCMP256 }
	};
	unsigned int result = 0;

	for (unsigned int i = 0; i < ARRAY_SIZE(map); i++)
		if (cipher & (1u << map[i].vendor))
			result |= map[i].iwinfo;
	return result;
}

static int mtk_get_encryption(const char *dev, char *buf)
{
	char ifname[IFNAMSIZ];
	struct hg_radio_info info;
	unsigned int authMode, encryMode;
	struct iwinfo_crypto_entry *c = (struct iwinfo_crypto_entry *)buf;

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	if (!mtk_is_ifup(ifname))
		return -1;

	memset(c, 0, sizeof(*c));
	if (!mtk_get_radio_info(dev, &info))
	{
		authMode = info.auth_mode;
		encryMode = info.pair_cipher;

		c->auth_algs |= IWINFO_AUTH_OPEN;
		if (IS_AKM_SHARED(authMode))
			c->auth_algs |= IWINFO_AUTH_SHARED;			

		if (IS_AKM_WPA1(authMode) || IS_AKM_FT_WPA2(authMode) || IS_AKM_WPANONE(authMode) ||
			IS_AKM_WPA3(authMode) || IS_AKM_WPA2(authMode) || IS_AKM_WPA3_192BIT(authMode) ||
			IS_AKM_WPA2_SHA256(authMode) || IS_AKM_SUITEB_SHA256(authMode) ||
			IS_AKM_FT_WPA2_SHA384(authMode))
			c->auth_suites |= IWINFO_KMGMT_8021x;

		if (IS_AKM_WPA1PSK(authMode) || IS_AKM_WPA2PSK(authMode) || IS_AKM_FT_WPA2PSK(authMode) ||
			IS_AKM_WPA2PSK_SHA256(authMode))
			c->auth_suites |= IWINFO_KMGMT_PSK;

		if (IS_AKM_FT_SAE_SHA256(authMode) || IS_AKM_SAE_SHA256(authMode))
			c->auth_suites |= IWINFO_KMGMT_SAE;

		if (IS_AKM_OWE(authMode))
			c->auth_suites |= IWINFO_KMGMT_OWE;

		if (IS_AKM_WPA1(authMode) || IS_AKM_WPA1PSK(authMode))
			c->wpa_version |= 1 << 0;

		if (IS_AKM_WPA2(authMode) || IS_AKM_WPA2PSK(authMode) || IS_AKM_FT_WPA2(authMode) ||
			IS_AKM_FT_WPA2PSK(authMode) || IS_AKM_WPA2_SHA256(authMode) || IS_AKM_WPA2PSK_SHA256(authMode) ||
			IS_AKM_FT_WPA2_SHA384(authMode))
			c->wpa_version |= 1 << 1;

		if (IS_AKM_WPA3(authMode) || IS_AKM_WPA3PSK(authMode) ||
			IS_AKM_WPA3_192BIT(authMode) || IS_AKM_OWE(authMode) ||
			IS_AKM_FT_SAE_SHA256(authMode))
			c->wpa_version |= 1 << 2;

		c->pair_ciphers = mtk_cipher_mask(encryMode);
		c->group_ciphers = mtk_cipher_mask(info.group_cipher);

		if (IS_AKM_OPEN(authMode) && IS_CIPHER_NONE(encryMode))
			c->enabled = 0;
		else
			c->enabled = 1;

		return 0;
	}

	return -1;
}

static int mtk_get_phyname(const char *dev, char *buf)
{
	char ifname[IFNAMSIZ];

	if (mtk_dev2phy(dev, ifname, sizeof(ifname)) < 0)
		return -1;

	strcpy(buf, ifname);

	return 0;
}

static int mtk_get_mbssid_support(const char *dev, int *buf)
{
	*buf = 1;
	return 0;
}

static int mtk_get_hardware_id(const char *dev, char *buf)
{
	struct iwinfo_hardware_id *id = (struct iwinfo_hardware_id *)buf;
	int ret = 0;

	memset(id, 0, sizeof(*id));

	ret = iwinfo_hardware_id_from_mtd(id);

	if (ret != 0)
		ret = mtk_get_id_by_l1util(dev, id);

	if (ret != 0)
		ret = mtk_get_id_from_l1profile(id);

	return ret;
}

static const struct iwinfo_hardware_entry *
mtk_get_hardware_entry(const char *dev)
{
	struct iwinfo_hardware_id id;

	if (mtk_get_hardware_id(dev, (char *)&id))
		return NULL;

	return iwinfo_hardware(&id);
}

static int mtk_get_hardware_name(const char *dev, char *buf)
{
	const struct iwinfo_hardware_entry *hw;
	struct iwinfo_hardware_id id;

	if ((hw = mtk_get_hardware_entry(dev)))
		sprintf(buf, "%s %s", hw->vendor_name, hw->device_name);
	else if (!mtk_get_hardware_id(dev, (char *)&id) &&
	         id.vendor_id == 0x14c3 && id.device_id == 0x7916)
		sprintf(buf, "%s", "MediaTek MT7916");
	else
		sprintf(buf, "%s", "MediaTek");

	return 0;
}

static int mtk_get_txpower_offset(const char *dev, int *buf)
{
	/* Stub */
	*buf = 0;
	return -1;
}

static int mtk_get_frequency_offset(const char *dev, int *buf)
{
	/* Stub */
	*buf = 0;
	return -1;
}

const struct iwinfo_ops mtk_ops = {
	.name             = "mtk",
	.probe            = mtk_probe,
	.channel          = mtk_get_channel,
	.center_chan1     = mtk_get_center_chan1,
	.center_chan2     = mtk_get_center_chan2,
	.frequency        = mtk_get_frequency,
	.frequency_offset = mtk_get_frequency_offset,
	.txpower          = mtk_get_txpower,
	.txpower_offset   = mtk_get_txpower_offset,
	.bitrate          = mtk_get_bitrate,
	.signal           = mtk_get_signal,
	.noise            = mtk_get_noise,
	.quality          = mtk_get_quality,
	.quality_max      = mtk_get_quality_max,
	.mbssid_support   = mtk_get_mbssid_support,
	.hwmodelist       = mtk_get_hwmodelist,
	.htmodelist       = mtk_get_htmodelist,
	.htmode           = mtk_get_htmode,
	.mode             = mtk_get_mode,
	.ssid             = mtk_get_ssid,
	.bssid            = mtk_get_bssid,
	.country          = mtk_get_country,
	.countrylist      = mtk_get_countrylist,
	.hardware_id      = mtk_get_hardware_id,
	.hardware_name    = mtk_get_hardware_name,
	.encryption       = mtk_get_encryption,
	.phyname          = mtk_get_phyname,
	.assoclist        = mtk_get_assoclist,
	.txpwrlist        = mtk_get_txpwrlist,
	.scanlist         = mtk_get_scanlist,
	.survey           = mtk_get_survey,
	.freqlist         = mtk_get_freqlist,
	.close            = mtk_close,
};
