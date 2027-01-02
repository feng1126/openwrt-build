# Pinned OpenNPU source snapshot

Upstream: https://sirherobrine23.com.br/airoha/OpenNPU.git
Commit: `7d2e33b7795106561066906ac3e299ab6791ff1b`
Archive: `airoha-hg-mt7916-npu-firmware-2026.11.16~7d2e33b7.tar.xz`
SHA256: `6f5f59fb56b7f334dbd3224277db34607bb8bc9783f2219309e5724f16067bd0`

This is an unmodified `git archive` of that commit, including its LICENSE.
It contains all 154 files checked by the HG source manifest. It contains no
prebuilt firmware, toolchain, local changes, or build artifacts. HG patches
remain separately reviewable in `mtwifi-an7581/experimental/opennpu/patches`.

The source archive is included because upstream TLS connectivity can fail.
OpenWrt copies it from this directory into its normal `dl` cache and verifies
`PKG_HASH`; `build.py` additionally verifies every pinned source file.
Source retrieval does not require a connection to upstream.

To reproduce from an existing Git repository containing the pinned commit:

```sh
python3 scripts/package-hg-opennpu-source.py /path/to/OpenNPU
```

The exporter ignores dirty working files, requires every archive file to match
the source manifest, and prints the resulting hash. A source update requires
reviewing the revision, manifest, archive, package version and PKG_HASH together.
