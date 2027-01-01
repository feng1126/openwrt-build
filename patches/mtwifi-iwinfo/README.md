# HG5585F MT7916 iwinfo backend

The build integration in `scripts/apply-mtwifi-iwinfo.py` copies `src/` into
OpenWrt's iwinfo package and applies `001-mtk-backend.patch`. Changes here are
included by `build.sh`; the incremental cache invalidates the iwinfo package
when these inputs change.

## Channel selection and associated client signal

The iwinfo list API takes an output-only `int *len`. Both rpcd and iwinfo callers
may supply zero or an uninitialized value; the output buffer is
`IWINFO_BUFSIZE` bytes. Treating the incoming length as capacity made nonempty
frequency and association lists fail, leaving LuCI without channel choices or
connected clients' RSSI.

The MT7916 driver used by this branch returns 40-byte
`RT_802_11_MAC_ENTRY` records, with a 16-bit `HTTRANSMIT_SETTING` (three MODE bits
at bit 13), padding, and a 32-bit last-RX word. The extended 48-byte record and
four-bit MODE definition from another MediaTek driver are incompatible. They
misalign later clients and decode HE rates as legacy rates. Static assertions
and fixtures cover this ABI. Signal is the strongest valid receive-chain RSSI;
missing RX rate samples remain unavailable instead of being reported as 1 Mbps.
When this host RX cache is zero, the backend queries `OID_802_11_STA_RATES`
(0x1983) for that client's MAC address. This existing TR-181 API reads the
firmware's station rates and returns whole Mbit/s, including when hardware
RX offload leaves `LastRxRate` unset. A valid, length-checked response is
converted to iwinfo's kbit/s; unsupported queries or missing stations remain
unknown without dropping their signal/client row. Its rate-only ABI has no
RX bandwidth/MCS/GI metadata, which must not be copied from the TX direction.
Fields unavailable through these ioctls remain zero/unknown; authentication and
traffic counters here are not measurements of link health.

Run the regression checks without OpenWrt or a router:

```sh
python3 tests/test-mtwifi-iwinfo-lists.py
```

On the router, check both interface and wireless-device names used by LuCI:

```sh
ubus call iwinfo freqlist '{"device":"MT7916_1_1"}'
ubus call iwinfo freqlist '{"device":"MT7916_1_2"}'
ubus call iwinfo assoclist '{"device":"ra0"}'
```

Live validation on 2027-01-01 used the installed iwinfo revision
`fddb86425d7ac61b7366a43236647ab7756768cc` with this backend, retaining both
nl80211 and MTK support. After replacing the userspace library and restarting
rpcd, both device-name forms returned 13 channels per band and the connected
X200 Pro returned RSSI and an HE TX rate. The original library was backed up at
`/root/hg-iwinfo-backup-20270101/libiwinfo.so.20230701` before replacement. This
change repairs reporting and channel choices; it does not force the phone to
negotiate 40 MHz or establish improved throughput.

## LuCI wireless view

`local_packages/mtkwifi/luci-app-mtwifi-cfg` supplies the wireless editor. Its
icon paths must use the SVG names supplied by current LuCI, as on the reference
router at 10.10.10.100. Old PNG paths leave broken images, whose fallback text
can stretch the client badge and collapse the table into overlapping or vertical
text. The view displays an unavailable rate as unknown, rather than 0 MHz; a valid
rate without RX metadata is displayed in Mbit/s without an invented width.
The device's original view is backed up at
`/root/hg-luci-backup-20270101/wireless.js`.

## Match the reference router's AP power badge

The MTK wireless view on 10.10.10.100 displays `getTXPower()` in its upper AP
badge; the lower association table displays each client's RSSI. Keep that same
meaning on HG5585F rather than substituting an average client signal for AP
power.

The reference driver's `011-fix-wext-txpwr.patch` reports management-frame power
from firmware. The HG port previously used fixed MAC register offsets instead,
returning zero. Patch `009-mtwifi-report-management-txpower.patch` and
`CONFIG_MGMT_TXPWR_CTRL=y` restore the equivalent firmware power cache query:
`(MgmtTxPwr[band] + EpaFeGain[band] + wdev->TxPwrDelta) / 2` dBm. Unsupported
interfaces and an uninitialized cache return errors instead of a bogus zero.
This needs a rebuilt driver/firmware; replacing the LuCI JS or libiwinfo alone
cannot apply this kernel-side change. The numeric power depends on this board's
calibration and must not be copied from the reference router.
