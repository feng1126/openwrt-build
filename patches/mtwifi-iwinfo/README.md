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
Fields unavailable through these legacy ioctls remain zero/unknown. The
versioned queries below add authentication and traffic counters with a rebuilt
driver; those counters are not measurements of TCP loss or link health.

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


## Operational fixes and versioned diagnostics (driver release 5)

Patch `010` enables the firmware power-percent command in ordinary builds,
where it was incorrectly conditional on test-mode support. Band, enable and
percentage arguments are validated. The LuCI control is explicitly a percentage:
100% requests no additional attenuation, subject to calibration and regulatory
limits. Lower percentages use the vendor's existing attenuation steps, not a
linear dBm conversion. This does not raise EEPROM or country power limits.

Patch `011` moves cross-band MLME diagnostics outside the queue spinlock and
limits them to one message per five seconds, retaining an event counter. Radio
PER calculations use 64-bit multiplication/division and handle failure-only
samples correctly. These are driver packet statistics, not TCP loss figures.

Patch `012` introduces fixed-size, version-checked radio/station queries (OIDs
0x09d1 and 0x09d2). The shared header is checked against the driver copy. This
avoids the incompatible optional hotspot security ABI and exposes separate
pairwise/group cipher bitmaps, center channels, authorization, cached client
counters and available RX PHY metadata. No credentials are exported. Host/cache
counters can omit traffic not accounted for by offload and may wrap or reset;
no destructive firmware counter query is added. Unsupported/older drivers keep
the legacy association and numeric RX-rate fallback. Newly added radio fields
remain unavailable until the matching driver is installed.

WEXT bitrates above signed 32-bit bps are decoded as unsigned before conversion,
so a 2401 Mbit/s link no longer appears negative. RX decoding validates mode,
MCS, bandwidth, GI and stream counts, including HE GI/DCM and CCK 5.5 Mbit/s.

Patch `013` includes real RSSI in MT7916 scan output and bounds the driver's
scan-result wait to approximately one second instead of one minute. The backend
still waits five seconds after starting a scan. Its parser checks headers,
truncated rows, pagination and output capacity, and handles empty results.
Older driver output without RSSI fails gracefully. Unsupported channel survey
returns an error with an empty output rather than exposing a null callback;
noise and channel utilization are not fabricated.

Regression checks:

```sh
python3 tests/test-mtwifi-iwinfo-lists.py
python3 tests/test-mtwifi-iwinfo-diagnostics.py
python3 tests/test-mtwifi-operational.py /path/to/mt79xx_20250408-705eb4.tar.xz
python3 tests/test-mtwifi-bw-diagnostics.py /path/to/mt79xx_20250408-705eb4.tar.xz
```

The parser/ABI and extracted operational code run under ASan/UBSan. All patches apply without fuzz. The patched module also compiled against prepared
Linux 6.18.71 headers with MAP R2 enabled. That isolated compile uses
`KBUILD_MODPOST_WARN=1` because the target OpenWrt Module.symvers is unavailable;
it does not replace a complete target firmware build or on-device validation.
These fixes do not establish a throughput gain or force a client to advertise
40 MHz. EasyMesh, 802.11r and real survey/noise reporting remain separate work.

A temporary candidate userspace library was checked on the existing router
without installing it system-wide or changing radio settings. Both radios
returned channel and association lists, including RSSI and numeric RX fallback,
while the older installed kernel did not implement the new OIDs. This checks
backward compatibility, not the new kernel queries or power behavior on hardware.


## DBDC receive routing (driver release 6)

Patch `014-mtwifi-dbdc-rx-management.patch` ports the receive selection and
channel fallback fix from `feff681` without duplicating patch 011's logging.
Unassociated management frames select an MBSS by its hardware band binding,
independent of DEFAULT_5G_PROFILE's array order. An active matching interface
is preferred; a missing band is rejected. RX channel metadata takes precedence,
with the selected interface channel as fallback instead of the adapter-wide
last channel, which may belong to the other radio.

```sh
python3 tests/test-mtwifi-dbdc-rx.py /path/to/mt79xx_20250408-705eb4.tar.xz
```

The test reproduces both regressions on the unmodified vendor code and checks
both profile orders, known/unknown peers, multiple BSSes, absent bands and scan
channels. It also checks that diagnostics remain outside the queue lock.

On-device validation of the preceding release 5 firmware confirmed 21/22 dBm
management power reporting, 573/2401 Mbit/s interface rates, center channels and
client RX metadata/counters. The same boot still recorded cross-band MLME
events and kernel warnings in netdev address bookkeeping and WPA buffer
annotations. Those warnings require separate investigation; they do not prove
that DBDC routing accounts for all throughput problems. Patch 014 needs another
firmware build and on-device validation.

Existing defaults already have VHT_BW=2 on 5 GHz and HT_BSSCoexistence=0.
Runtime UCI settings override generated profiles; applying default changes does
not automatically change preserved settings. A 160 MHz channel starting at 36
covers DFS channels. Disabling coexistence does not override a client's 20 MHz
capability declaration. IgmpSnEnable enables group-aware snooping/cloning, not
a general ARP/mDNS/broadcast conversion switch; unknown-group handling depends
on build options. Keep it unchanged until multicast compatibility is tested.

### Association freshness and panel LEDs

The MT7916 profiles previously disabled `StationKeepAlive`. Enable 15-second
wireless null-frame probes for every AP, including generated profiles restored
across upgrades. This lets the driver's own ACK/statistics logic refresh or age
associations; DHCP lease names, IP ping responses and fixed client MAC addresses
are not used to decide whether a wireless station is connected.

Patch 015 also permits legacy power-save cleanup when firmware confirms failed
probes: at least 60 seconds idle, a valid probing/statistics window, zero
successful transmissions and the configured failure threshold (minimum three).
Idle time alone never overrides the legacy power-save exemption. TWT's existing
protection is retained and the age check now uses its adjusted idle timeout.
Cleanup follows the driver's probing/aging schedule, not an immediate UI timer.

`96-hg5585f-leds` adds missing LAN/WLAN defaults and uses the current Ethernet WAN
port for `blue:wan-online`. That lamp indicates Ethernet link/activity, not
Internet reachability. PON registration/LOS defaults and custom UCI LED sections
are retained. WLAN activity currently follows the primary `ra0` interface.
