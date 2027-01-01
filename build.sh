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
domestic_mirrors=${HG_DOMESTIC_MIRRORS:-$([[ ${GITHUB_ACTIONS:-} == true ]] && echo 0 || echo 1)}
github_download_proxy=${HG_GITHUB_DOWNLOAD_PROXY:-$([[ ${GITHUB_ACTIONS:-} == true ]] && echo 0 || echo https://ghproxy.net)}
# Standard proxy variables are inherited by Git, curl and OpenWrt downloaders.
# HG_* overrides let callers configure them without changing the host environment.
if [[ -n ${HG_HTTP_PROXY:-} ]]; then export http_proxy="$HG_HTTP_PROXY" HTTP_PROXY="$HG_HTTP_PROXY"; fi
if [[ -n ${HG_HTTPS_PROXY:-} ]]; then export https_proxy="$HG_HTTPS_PROXY" HTTPS_PROXY="$HG_HTTPS_PROXY"; fi
if [[ -n ${HG_ALL_PROXY:-} ]]; then export all_proxy="$HG_ALL_PROXY" ALL_PROXY="$HG_ALL_PROXY"; fi
if [[ -n ${HG_NO_PROXY:-} ]]; then export no_proxy="$HG_NO_PROXY" NO_PROXY="$HG_NO_PROXY"; fi
mkdir -p "$work/logs"
exec > >(tee -a "$work/logs/build.log") 2>&1
trap 'echo "Build failed at line $LINENO; see $work/logs/build.log" >&2' ERR

if [[ ! -f "$work/target/linux/airoha/Makefile" ]]; then
  echo "OpenWrt source not found at $work; set OPENWRT_DIR to its path." >&2
  exit 1
fi
echo 'Clearing build outputs while keeping downloaded source archives in dl/.'
rm -rf -- "$work/build_dir" "$work/staging_dir" "$work/tmp" "$work/bin" "$work/.ccache"
if [[ -d "$work/.git" && -n $(git -C "$work" status --porcelain --untracked-files=no) ]]; then
  echo 'Restoring tracked OpenWrt source files before applying patches.'
  git -C "$work" restore --staged --worktree .
fi
cd "$repo"
# A previous interrupted build may leave untracked PON overlay files behind.
# Remove only files that exactly match this repository's pinned overlay.
python3 - "$repo" "$work" <<'PY'
import json, pathlib, shutil, sys
repo, source = map(pathlib.Path, sys.argv[1:])
manifest = json.loads((repo / 'patches/pon/sources.json').read_text())
for name, expected in manifest['overlay_base_sha256'].items():
    if expected is not None:
        continue
    target = source / name
    overlay = repo / 'patches/pon/overlay' / name
    if target.exists() and target.read_bytes() == overlay.read_bytes():
        target.unlink()
        print(f'Removed stale generated PON overlay: {name}')
installed = source / 'package/custom/pon'
bundle = repo / 'local_packages/pon'
def files(directory):
    return {str(p.relative_to(directory)): p.read_bytes()
            for p in directory.rglob('*') if p.is_file()}
if installed.exists():
    if files(installed) == files(bundle):
        shutil.rmtree(installed)
        print('Removed stale generated PON package copy')
for name in ('dts', 'kernel-patches'):
    source_dir = repo / 'patches/hg5585f-cu' / name
    target_dir = source / 'target/linux/airoha' / ('dts' if name == 'dts' else 'patches-6.18')
    for original in source_dir.iterdir():
        target = target_dir / original.name
        if target.is_file() and target.read_bytes() == original.read_bytes():
            target.unlink()
            print(f'Removed stale generated HG file: {target.relative_to(source)}')
for name in ('fullconenat-nft',):
    installed = source / 'package/custom' / name
    bundle = repo / 'local_packages' / name
    if installed.exists() and files(installed) == files(bundle):
        shutil.rmtree(installed)
        print(f'Removed stale generated package: {name}')
PY
python3 scripts/apply-pon.py "$work"
python3 scripts/apply-hg5585f-cu.py "$work"
cp patches/hg5585f-cu/kernel-patches/142-net-wireless-expose-wext-for-mtwifi.patch "$work/target/linux/airoha/patches-6.18/"
python3 scripts/apply-mtwifi-iwinfo.py "$work"
python3 scripts/fix-uhttpd-ucode-status.py "$work"
sed -i 's/kmod-mt7915e kmod-mt7916-firmware wpad-openssl/kmod-mtwifi-an7581 wifi-dats mtwifi-cfg luci-app-mtwifi-cfg wifi-scripts wireless-tools iwinfo/' "$work/target/linux/airoha/image/an7581.mk"
cat configs/hg5585f-cu-mtwifi.kernel.config >> "$work/target/linux/airoha/an7581/config-6.18"
mkdir -p "$work/package/custom"
# These package copies are generated from this repository on every build.
# Replace the whole copy so removed patches and old nested copies cannot survive.
sync_custom_package() {
  local package_source="$1"
  local package_name="${package_source##*/}"
  local package_target="$work/package/custom/$package_name"
  if [[ ! -f "$package_source/Makefile" ]]; then
    echo "Missing custom package: $package_source" >&2
    return 1
  fi
  rm -rf -- "$package_target"
  cp -a -- "$package_source" "$package_target"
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
for pkg in luci-app-airoha-npu airoha-en7581-mt7916-npu-firmware luci-app-wechatpush wrtbwmon luci-app-socat luci-app-zerotier luci-app-natmapt natmapt npc luci-app-nps luci-app-adguardhome; do
  sync_custom_package "$repo/local_packages/$pkg"
done
for pkg in mtwifi-an7581 wifi-dats datconf mtwifi-cfg luci-app-mtwifi-cfg; do
  sync_custom_package "$repo/local_packages/mtkwifi/$pkg"
  diff -qr "$repo/local_packages/mtkwifi/$pkg" "$work/package/custom/$pkg"
done
sync_custom_package "$repo/local_packages/openwrt-passwall/luci-app-passwall"
cp -a local_packages/openwrt-passwall-packages/. "$work/package/custom/"
if [[ ! -d "$work/package/custom/luci-theme-argon" ]]; then
  echo 'Missing local luci-theme-argon in openwrt/package/custom/' >&2
  exit 1
fi
cd "$work"
sed -i '/^src-git video /d' feeds.conf.default
./scripts/feeds update -a
./scripts/feeds install -a
rm -f package/feeds/luci/luci-app-adguardhome
if [[ -d feeds/luci/.git ]]; then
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
EOF
echo "Generating configuration (log: $work/logs/defconfig.log)"
make defconfig > "$work/logs/defconfig.log" 2>&1
grep -qx 'CONFIG_TARGET_airoha_an7581_DEVICE_fiberhome_hg5585f-cu=y' .config
grep -qx 'CONFIG_PACKAGE_kmod-mtwifi-an7581=y' .config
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
echo "Downloading sources with $download_jobs parallel jobs (log: $work/logs/download.log)"
make -j"$download_jobs" download > "$work/logs/download.log" 2>&1
echo "Compiling with $jobs jobs (log: $work/logs/compile.log)"
make -j"$jobs" V=s > "$work/logs/compile.log" 2>&1
echo "Build complete: $work/bin/targets/airoha/an7581"
