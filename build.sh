#!/usr/bin/env bash
# Local equivalent of the HG5585F-CU mtwifi workflow. Run on Linux with
# OpenWrt build dependencies installed: cd /path/to/openwrt-build && bash build.sh
set -Eeuo pipefail
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
work=${OPENWRT_DIR:-"$repo/openwrt"}
if [[ ! -f "$work/target/linux/airoha/Makefile" && -f "$PWD/target/linux/airoha/Makefile" ]]; then
  work="$PWD"
fi
jobs=${HG_JOBS:-$(nproc)}
download_jobs=${HG_DOWNLOAD_JOBS:-16}
update_feeds=${HG_UPDATE_FEEDS:-auto}
clean_build=${HG_CLEAN:-0}
npu_transport=${HG_NPU_TRANSPORT:-0}
domestic_mirrors=${HG_DOMESTIC_MIRRORS:-$([[ ${GITHUB_ACTIONS:-} == true ]] && echo 0 || echo 1)}
github_download_proxy=${HG_GITHUB_DOWNLOAD_PROXY:-$([[ ${GITHUB_ACTIONS:-} == true ]] && echo 0 || echo https://ghproxy.net)}
# Standard proxy variables are inherited by Git, curl and OpenWrt downloaders.
# HG_* overrides let callers configure them without changing the host environment.
if [[ -n ${HG_HTTP_PROXY:-} ]]; then export http_proxy="$HG_HTTP_PROXY" HTTP_PROXY="$HG_HTTP_PROXY"; fi
if [[ -n ${HG_HTTPS_PROXY:-} ]]; then export https_proxy="$HG_HTTPS_PROXY" HTTPS_PROXY="$HG_HTTPS_PROXY"; fi
if [[ -n ${HG_ALL_PROXY:-} ]]; then export all_proxy="$HG_ALL_PROXY" ALL_PROXY="$HG_ALL_PROXY"; fi
if [[ -n ${HG_NO_PROXY:-} ]]; then export no_proxy="$HG_NO_PROXY" NO_PROXY="$HG_NO_PROXY"; fi
if [[ ! -f "$work/target/linux/airoha/Makefile" ]]; then
  echo "OpenWrt source not found at $work; set OPENWRT_DIR to its path." >&2
  exit 1
fi
work=$(cd "$work" && pwd)
if [[ $(git -C "$work" rev-parse --show-toplevel) != "$work" ]]; then
  echo 'OPENWRT_DIR must be a separate OpenWrt Git checkout.' >&2
  exit 1
fi
echo "Using existing OpenWrt checkout: $work @ $(git -C "$work" rev-parse --short HEAD)"
case "$update_feeds" in auto|0|1) ;; *) echo 'HG_UPDATE_FEEDS must be auto, 0 or 1' >&2; exit 1 ;; esac
case "$clean_build" in 0|1) ;; *) echo 'HG_CLEAN must be 0 or 1' >&2; exit 1 ;; esac
case "$npu_transport" in 0|1) ;; *) echo 'HG_NPU_TRANSPORT must be 0 or 1' >&2; exit 1 ;; esac
mkdir -p "$work/logs" "$work/.hg-build-cache"
# Source preparation and build outputs must not be shared by concurrent runs.
build_lock="$work/.hg-build-cache/build.lock"
# Opening a contended lock must not erase the current owner's diagnostic record.
exec 9>>"$build_lock"
if ! python3 "$repo/scripts/hg-build-processes.py" acquire "$work" "$repo" "$$"; then
  exec 9>&-
  echo 'Could not safely stop the previous HG build; no new build was started.' >&2
  lock_owner=''
  IFS= read -r lock_owner < "$build_lock" || true
  [[ -z "$lock_owner" ]] || printf 'Recorded owner: %s\n' "$lock_owner" >&2
  printf 'Lock: %s\nBuild log: %s/logs/build.log\n' "$build_lock" "$work" >&2
  if command -v fuser >/dev/null 2>&1; then
    fuser -v "$build_lock" >&2 || true
  fi
  echo 'Inspect the reported holder before retrying. Do not delete the lock file.' >&2
  exit 1
fi
# tee must not prolong the lock lifetime when another writer keeps its pipe open.
# Real build children retain fd 9 so interrupted, still-running work stays locked.
exec > >(tee -a "$work/logs/build.log" 9>&-) 2>&1
trap 'echo "Build failed at line $LINENO; see $work/logs/build.log" >&2' ERR
hg_build_exit() {
  local status=$?
  trap - EXIT
  trap '' INT TERM
  # Reap this build's still-running children before releasing its lock. This
  # also runs after make errors, Ctrl+C and TERM; caches are left untouched.
  if ! python3 "$repo/scripts/hg-build-processes.py" drain "$work" "$repo" "$$"; then
    echo 'Some build descendants remain; the next run will check them again.' >&2
    [[ "$status" != 0 ]] || status=1
  fi
  exec 9>&-
  exit "$status"
}
trap hg_build_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
hg_build_run() {
  # An explicit wait lets TERM/INT reach our traps immediately instead of
  # deferring them until a foreground make/download command finishes.
  "$@" <&0 &
  local child=$!
  wait "$child"
}
if [[ "$clean_build" == 1 ]]; then
  echo 'Explicit clean build: removing outputs; keeping dl/ and .ccache/.'
  rm -rf -- "$work/build_dir" "$work/staging_dir" "$work/tmp" "$work/bin"
else
  echo 'Incremental build: retaining build_dir/, staging_dir/, tmp/, bin/ and .ccache/.'
fi
python3 "$repo/scripts/hg-build-cache.py" begin "$work"
if [[ -n $(git -C "$work" status --porcelain --untracked-files=no) ]]; then
  echo 'Restoring tracked OpenWrt source files before applying patches.'
  git -C "$work" restore --staged --worktree .
fi
cd "$repo"
# Refresh the generated overlay paths, including an interrupted older build.
python3 - "$repo" "$work" <<'PY'
import json, pathlib, shutil, sys
repo, source = map(pathlib.Path, sys.argv[1:])
manifest = json.loads((repo / 'patches/pon/sources.json').read_text())
for name, expected in manifest['overlay_base_sha256'].items():
    if expected is not None:
        continue
    target = source / name
    if target.is_file():
        target.unlink()
        print(f'Removed stale generated PON overlay: {name}')
installed = source / 'package/custom/pon'
if installed.exists():
    shutil.rmtree(installed)
    print('Removed generated PON package copy for refresh')
for name in ('dts', 'kernel-patches'):
    source_dir = repo / 'patches/hg5585f-cu' / name
    target_dir = source / 'target/linux/airoha' / ('dts' if name == 'dts' else 'patches-6.18')
    for original in source_dir.iterdir():
        target = target_dir / original.name
        if target.is_file():
            target.unlink()
            print(f'Removed stale generated HG file: {target.relative_to(source)}')
for name in ('fullconenat-nft',):
    installed = source / 'package/custom' / name
    if installed.exists():
        shutil.rmtree(installed)
        print(f'Removed stale generated package: {name}')
PY
python3 scripts/apply-pon.py "$work"
python3 scripts/apply-hg5585f-cu.py "$work"
cp patches/hg5585f-cu/kernel-patches/142-net-wireless-expose-wext-for-mtwifi.patch "$work/target/linux/airoha/patches-6.18/"
python3 scripts/apply-mtwifi-iwinfo.py "$work"
# The local mtwifi path does not copy the shared files/ overlay wholesale.
for default in 96-hg5585f-leds 97-hg5585f-retire-client-guard; do
  install -Dm755 "$repo/files/etc/uci-defaults/$default" "$work/files/etc/uci-defaults/$default"
done
hg_build_run python3 scripts/fix-uhttpd-ucode-status.py "$work"
sed -i 's/kmod-mt7915e kmod-mt7916-firmware wpad-openssl/kmod-mtwifi-an7581 wifi-dats mtwifi-cfg luci-app-mtwifi-cfg wifi-scripts wireless-tools iwinfo/' "$work/target/linux/airoha/image/an7581.mk"
cat configs/hg5585f-cu-mtwifi.kernel.config >> "$work/target/linux/airoha/an7581/config-6.18"
mkdir -p "$work/package/custom"
# Exact content synchronization removes stale patches without touching identical
# files. The final source snapshot also preserves mtimes after overlay generation.
sync_custom_package() {
  local package_source="$1"
  local package_name="${package_source##*/}"
  local package_target="$work/package/custom/$package_name"
  if [[ ! -f "$package_source/Makefile" ]]; then
    echo "Missing custom package: $package_source" >&2
    return 1
  fi
  python3 "$repo/scripts/hg-build-cache.py" sync "$package_source" "$package_target"
}
for pkg in default-settings autosamba automount; do
  sync_custom_package "$repo/local_packages/$pkg"
done
# HG uses LAN 192.168.1.0/24 so it cannot overlap a 10.10.10.0/24 WAN.
sed -i "s/network.lan.ipaddr='10.10.10.10'/network.lan.ipaddr='192.168.1.1'/" "$work/package/custom/default-settings/files/99-default-settings"
cat >> "$work/package/custom/default-settings/files/99-default-settings" <<'EOF'

# Allow LuCI on the HG WAN IPv4 address.
uci set firewall.wan_luci=rule
uci set firewall.wan_luci.name='Allow-LuCI-from-WAN-IPv4'
uci set firewall.wan_luci.src='wan'
uci set firewall.wan_luci.proto='tcp'
uci set firewall.wan_luci.dest_port='80 443'
uci set firewall.wan_luci.family='ipv4'
uci set firewall.wan_luci.target='ACCEPT'
uci commit firewall
EOF
for pkg in luci-app-airoha-npu airoha-en7581-mt7916-npu-firmware airoha-hg-mt7916-npu-firmware luci-app-wechatpush wrtbwmon luci-app-socat luci-app-zerotier luci-app-natmapt natmapt luci-app-adguardhome; do
  sync_custom_package "$repo/local_packages/$pkg"
done
for pkg in mtwifi-an7581 wifi-dats datconf mtwifi-cfg luci-app-mtwifi-cfg; do
  sync_custom_package "$repo/local_packages/mtkwifi/$pkg"
  diff -qr "$repo/local_packages/mtkwifi/$pkg" "$work/package/custom/$pkg"
done
sync_custom_package "$repo/local_packages/openwrt-passwall/luci-app-passwall"
for package_source in "$repo/local_packages/openwrt-passwall-packages"/*; do
  if [[ -f "$package_source/Makefile" ]]; then
    sync_custom_package "$package_source"
  fi
done
python3 "$repo/scripts/hg-build-cache.py" prune "$work"
if [[ ! -d "$work/package/custom/luci-theme-argon" ]]; then
  echo 'Missing local luci-theme-argon in openwrt/package/custom/' >&2
  exit 1
fi
cd "$work"
sed -i '/^src-git video /d' feeds.conf.default
feeds_signature=$(sha256sum feeds.conf.default | cut -d ' ' -f 1)
previous_feeds_signature=$(cat .hg-build-cache/feeds.sha256 2>/dev/null || true)
if [[ "$update_feeds" == 1 || ( "$update_feeds" == auto && ( "$feeds_signature" != "$previous_feeds_signature" || ! -d feeds/luci ) ) ]]; then
  # Restore only feed files patched by this build, so their generated edits do
  # not prevent a requested upstream feed update. They are reapplied below.
  python3 - "$work" <<'PY'
from pathlib import Path
import subprocess
import sys
tree = Path(sys.argv[1])
for feed in (tree / 'feeds').glob('*'):
    if not feed.is_dir() or not (feed / '.git').exists():
        continue
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=feed).decode().split('\0')
    paths = [name for name in tracked if name and (
        name.startswith('applications/luci-app-firewall/') or
        name.endswith('/smartdns.js') or
        name in ('net/zerotier/files/etc/init.d/zerotier', 'net/zerotier/files/zerotier.init'))]
    if paths:
        subprocess.run(['git', 'restore', '--staged', '--worktree', '--', *paths], cwd=feed, check=True)
PY
  hg_build_run ./scripts/feeds update -a
else
  echo 'Reusing downloaded feeds; use HG_UPDATE_FEEDS=1 to update upstream feeds.'
fi
hg_build_run ./scripts/feeds install -a
printf '%s\n' "$feeds_signature" > .hg-build-cache/feeds.sha256
rm -f package/feeds/luci/luci-app-adguardhome
if [[ -e feeds/luci/.git ]]; then
  git -C feeds/luci restore --staged --worktree applications/luci-app-firewall
fi
cd "$repo"
python3 scripts/fix-zerotier-config-path.py "$work"
python3 scripts/fix-smartdns-status.py "$work"
python3 scripts/apply-fullcone.py "$work"
cd "$work"
cp "$repo/configs/hg5585f-cu.config" .config
sed -i '/^CONFIG_PACKAGE_kmod-mt7915e=/d; /^CONFIG_PACKAGE_kmod-mt7916-firmware=/d' .config
cat >> .config <<'EOF'
# CONFIG_PACKAGE_kmod-mt7915e is not set
# CONFIG_PACKAGE_kmod-mt7916-firmware is not set
CONFIG_PACKAGE_kmod-mtwifi-an7581=y
CONFIG_PACKAGE_wifi-dats=y
CONFIG_PACKAGE_mtwifi-cfg=y
CONFIG_PACKAGE_luci-app-mtwifi-cfg=y
CONFIG_PACKAGE_wifi-scripts=y
CONFIG_PACKAGE_wireless-tools=y
CONFIG_CCACHE=y
CONFIG_AUTOREBUILD=y
# CONFIG_AUTOREMOVE is not set
EOF
if [[ "$npu_transport" == 1 ]]; then
  echo 'Building experimental matched HG NPU RX/TX/PPE firmware and driver (hardware validation pending).'
  HG_NPU_CROSS_COMPILE=$(python3 "$repo/scripts/hg-rv32-toolchain.py" --cache "$work/dl/hg-rv32")
  export HG_NPU_CROSS_COMPILE
  python3 "$repo/scripts/configure-hg-npu.py" "$work"
  cat >> .config <<'EOF'
CONFIG_PACKAGE_airoha-hg-mt7916-npu-firmware=y
CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT=y
EOF
else
  cat >> .config <<'EOF'
# CONFIG_PACKAGE_airoha-hg-mt7916-npu-firmware is not set
# CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT is not set
EOF
fi
echo "Generating configuration (log: $work/logs/defconfig.log)"
make defconfig > "$work/logs/defconfig.log" 2>&1
grep -qx 'CONFIG_TARGET_airoha_an7581_DEVICE_fiberhome_hg5585f-cu=y' .config
grep -qx 'CONFIG_PACKAGE_kmod-mtwifi-an7581=y' .config
if grep -Eq '^CONFIG_PACKAGE_(nps|npc|luci-app-nps|luci-i18n-nps-[^=]+)=(y|m)$' .config; then
  echo 'NPS packages must not be selected for firmware builds.' >&2
  exit 1
fi
if [[ "$domestic_mirrors" == 1 ]]; then
  echo 'Prioritizing domestic mirrors already listed by OpenWrt; original sources remain as fallbacks.'
  python3 - <<'PY'
import json
from pathlib import Path
path = Path('scripts/projectsmirrors.json')
mirrors = json.loads(path.read_text())
for project in ('@DEBIAN', '@APACHE', '@GNU', '@KERNEL', '@GNOME'):
    if project in mirrors:
        mirrors[project].sort(key=lambda url: 0 if any(
            host in url for host in ('mirrors.ustc.edu.cn/', 'mirrors.tuna.tsinghua.edu.cn/')
        ) else 1)
path.write_text(json.dumps(mirrors, indent=4) + '\n')
PY
fi
if [[ "$github_download_proxy" != 0 ]]; then
  echo "Trying $github_download_proxy for GitHub file downloads; original URLs remain as fallbacks."
  HG_GITHUB_DOWNLOAD_PROXY="$github_download_proxy" python3 - <<'PY'
import os
from pathlib import Path
from urllib.parse import urlparse

proxy = os.environ['HG_GITHUB_DOWNLOAD_PROXY'].rstrip('/')
parsed = urlparse(proxy)
if parsed.scheme != 'https' or not parsed.hostname or any(c in proxy for c in "'\n\r\\"):
    raise SystemExit('HG_GITHUB_DOWNLOAD_PROXY must be an HTTPS URL or 0')
path = Path('scripts/download.pl')
source = path.read_text()
anchor = '@mirrors = localmirrors();\n'
addition = '''# Local build: try a GitHub file proxy first, then the original URL.
my $github_file_proxy = '__PROXY__';
@ARGV = map {
    if (m!^https://(?:github\\.com|raw\\.githubusercontent\\.com|codeload\\.github\\.com)/!i) {
        ($github_file_proxy . '/' . $_, $_)
    } else {
        ($_)
    }
} @ARGV;
'''.replace('__PROXY__', proxy)
if addition not in source:
    if anchor not in source:
        raise SystemExit('OpenWrt downloader changed: cannot insert GitHub proxy fallback')
    path.write_text(source.replace(anchor, anchor + addition, 1))
mirrors_path = Path('scripts/projectsmirrors.json')
import json
mirrors = json.loads(mirrors_path.read_text())
github = mirrors.get('@GITHUB', [])
proxied_raw = proxy + '/https://raw.githubusercontent.com'
if proxied_raw not in github:
    github.insert(0, proxied_raw)
    mirrors['@GITHUB'] = github
    mirrors_path.write_text(json.dumps(mirrors, indent=4) + '\n')
PY
fi
python3 "$repo/scripts/hg-build-cache.py" finish "$work"
while IFS= read -r clean_target; do
  [[ -n "$clean_target" ]] || continue
  echo "Source inputs changed: make $clean_target"
  hg_build_run make "$clean_target" V=s >> "$work/logs/incremental-clean.log" 2>&1
done < "$work/.hg-build-cache/clean-targets"
python3 "$repo/scripts/hg-build-cache.py" commit "$work"
echo "Downloading sources with $download_jobs parallel jobs (log: $work/logs/download.log)"
hg_build_run make -j"$download_jobs" download > "$work/logs/download.log" 2>&1
echo "Compiling with $jobs jobs (log: $work/logs/compile.log)"
hg_build_run make -j"$jobs" V=s > "$work/logs/compile.log" 2>&1
echo "Build complete: $work/bin/targets/airoha/an7581"
