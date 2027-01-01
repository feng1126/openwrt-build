#!/usr/bin/env python3
"""Add the vendor mtwifi iwinfo backend to the HG trial build."""
from pathlib import Path
import shutil
import sys

root = Path(__file__).resolve().parents[1]
tree = Path(sys.argv[1])
package = tree / "package/network/utils/iwinfo"
makefile = package / "Makefile"
text = makefile.read_text()
old = 'BACKENDS="nl80211" \\\n'
if text.count(old) != 1 or 'define Build/Prepare\n' in text:
    raise SystemExit("iwinfo package layout changed; review MTK backend integration")
text = text.replace(old, 'BACKENDS="nl80211 mtk" \\\n')
depends = 'DEPENDS:=+libnl-tiny +libuci +libubus +libiwinfo-data'
if text.count(depends) != 1:
    raise SystemExit("iwinfo library dependencies changed")
text = text.replace(depends, depends + ' +liblua')
# Keep OpenWrt's CONFIG_WIFI_SCRIPTS_UCODE split: wifi-scripts owns the
# iwinfo CLI in that mode, while this package still supplies libiwinfo.
if 'ifdef CONFIG_WIFI_SCRIPTS_UCODE\n  define Package/iwinfo/install' not in text:
    raise SystemExit("iwinfo CLI ownership condition changed")
anchor = 'define Build/InstallDev\n'
if text.count(anchor) != 1:
    raise SystemExit("iwinfo Build/InstallDev anchor changed")
text = text.replace(anchor, 'define Build/Prepare\n\t$(call Build/Prepare/Default)\n\t$(CP) ./src/* $(PKG_BUILD_DIR)/\nendef\n\n' + anchor)
makefile.write_text(text)
source = root / "patches/mtwifi-iwinfo"
(package / "src").mkdir(exist_ok=True)
(package / "patches").mkdir(exist_ok=True)
for file in (source / "src").iterdir():
    shutil.copy2(file, package / "src" / file.name)
shutil.copy2(source / "001-mtk-backend.patch", package / "patches/951-mtk-backend.patch")
print("Enabled MTK iwinfo backend for HG trial build")
