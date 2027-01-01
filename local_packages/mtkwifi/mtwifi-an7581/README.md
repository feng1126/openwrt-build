# HG5585F CU management-frame RX fix

The package retains the original trial branch's complete WEXT definitions,
5 GHz-first fixed-channel initialization, bounded MAC-table response, channel
list query, device-specific factory calibration, and netifd interface mapping.
The iwinfo channel-list OID is `0x09D0` on both sides. `wifi-scripts` provides
netifd wireless orchestration and its ucode CLI; libiwinfo remains the vendor
backend used by RPC. The RX fix follows these as patch 008.

Patch `008-mtwifi-dbdc-rx-management.patch` addresses the dual-band interface
mismatch observed during local CMCC RAX3000M ↔ HG5585F CU throughput tests.

The package enables `CONFIG_DEFAULT_5G_PROFILE=y`. This changes the MBSSID
profile order, but RX descriptors still identify the hardware radio by band ID.
The original `ap_dev_rx_mgmt_frm()` fallback selected MBSSID 0 for RX band 0,
and MBSSID `BssidNumPerBand[0]` for band 1. With a 5 GHz profile first, this can
select the other radio's interface for beacons and other management frames
without a matching station entry. MLME then reports an original/target band
mismatch as it redirects the frame.

The patch makes three bounded changes:

- Select the fallback AP by `HcGetBandByWdev()` rather than MBSSID position.
  Prefer an active, up interface on that radio; retain a same-band fallback for
  initialization and scan handling. Reject frames if no AP matches the RX band.
  A valid peer entry on the correct band still takes precedence.
- Use RX channel metadata when present, including off-channel scans. When it is
  absent, use the receiving interface's channel for both MLME selection and the
  queue entry, instead of the adapter-wide `LatchRfRegs.Channel` shared by both
  radios.
- Keep unexpected band-mismatch diagnostics before acquiring `Queue->Lock` and
  limit them to one per five seconds. Include RX channel and frame subtype for
  further diagnosis. This does not discard otherwise accepted frames or disable
  other driver diagnostics.

Regression verification uses the pinned vendor archive, applies the complete
package patch series with zero fuzz, and compiles the actual affected selection
and channel expressions with `-Wall -Wextra -Werror`:

```sh
python3 tests/test-mtwifi-dbdc-rx.py /path/to/mt79xx_20250408-705eb4.tar.xz
```

The unpatched source must reproduce both the reversed-profile selection bug and
the cross-radio missing-channel fallback. Patched cases cover both profile
orders, both RX bands, valid and stale peer entries, multiple AP interfaces,
missing bands, non-DBDC builds, and explicit scan channels. Tests also check that
the rate-limited diagnostic precedes the queue lock.

These checks do not replace a full Linux 6.18 OpenWrt module build and device
validation. After building, compare repeated 1 → 11 → 1 tests with identical
bandwidth and device placement, and retain logs and per-test counter deltas.
This fix does not establish that the channel throughput difference was caused
solely by the driver; it makes no throughput guarantee.

Local device checks on 2027-01-01 also reproduced a separate Broadcom-client
join failure on 2.4 GHz. A temporary, exact-module instruction-level trial of
the RX selection and missing-channel changes removed the mismatch messages,
but did not restore that client's 2.4 GHz connection; a 5 GHz control joined.
The trial was rolled back and is not included in this package. These results
do not establish that this source patch fixes the join failure. The complete
source-built module still needs device validation with per-frame RX channel,
band, subtype, and address diagnostics or an over-the-air capture.
