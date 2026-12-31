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
empty_cli = 'ifdef CONFIG_WIFI_SCRIPTS_UCODE\n  define Package/iwinfo/install\n\t:\n  endef\nelse\n'
if text.count(empty_cli) != 1:
    raise SystemExit("iwinfo CLI install condition changed")
text = text.replace(empty_cli, '')
cli_tail = '  endef\nendif\n\n$(eval $(call BuildPackage,libiwinfo))'
if text.count(cli_tail) != 1:
    raise SystemExit("iwinfo CLI install ending changed")
text = text.replace(cli_tail, '  endef\n\n$(eval $(call BuildPackage,libiwinfo))')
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
