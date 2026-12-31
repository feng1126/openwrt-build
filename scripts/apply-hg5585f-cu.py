#!/usr/bin/env python3
"""Install the HG5585F CU board files from PonWrt into patched official OpenWrt."""
from pathlib import Path
import argparse
import shutil

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / 'patches/hg5585f-cu'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    tree = parser.parse_args().source
    dts_dir = tree / 'target/linux/airoha/dts'
    image = tree / 'target/linux/airoha/image/an7581.mk'
    config = tree / 'target/linux/airoha/Makefile'
    kernel_config = tree / 'target/linux/airoha/an7581/config-6.18'
    kernel_patches = tree / 'target/linux/airoha/patches-6.18'
    network = tree / 'target/linux/airoha/an7581/base-files/etc/board.d/02_network'
    if 'KERNEL_PATCHVER:=6.18' not in config.read_text():
        raise SystemExit('HG5585F CU port requires Airoha Linux 6.18')
    original = image.read_text()
    if 'define Device/fiberhome_hg5585f-cu' in original:
        raise SystemExit('HG5585F CU already exists upstream; review before applying')
    if 'define Device/FitImageLzma' not in original:
        raise SystemExit('FIT image recipe changed; review HG5585F CU image definition')
    network_text = network.read_text()
    network_case = (BOARD / '02_network.case').read_text()
    if 'fiberhome,hg5585f-cu)' not in network_text:
        anchor = '\t*)\n\t\techo "Unsupported hardware. Network interfaces not initialized"'
        if network_text.count(anchor) != 1:
            raise SystemExit('AN7581 network defaults changed; review HG5585F CU LAN definition')
        network.write_text(network_text.replace(anchor, network_case + anchor))
    for board_file in sorted((BOARD / 'dts').iterdir()):
        target = dts_dir / board_file.name
        if target.exists():
            raise SystemExit(f'Board file already exists: {target}')
        shutil.copy2(board_file, target)
    soc_dts = dts_dir / 'an7581.dtsi'
    soc_text = soc_dts.read_text()
    anchor = '\t\tmmc0: mmc@1fa0e000 {'
    if soc_text.count(anchor) != 1 or 'pnand: nand-controller@1fa11000' in soc_text:
        raise SystemExit('AN7581 SoC DTS changed; review parallel NAND port')
    nodes = (BOARD / 'pnand-nodes.dtsi').read_text()
    soc_dts.write_text(soc_text.replace(anchor, nodes + '\n' + anchor))
    for kernel_patch in sorted((BOARD / 'kernel-patches').glob('*.patch')):
        target = kernel_patches / kernel_patch.name
        if target.exists():
            raise SystemExit(f'Kernel patch already exists: {target}')
        shutil.copy2(kernel_patch, target)
    config_text = kernel_config.read_text()
    for symbol in ('CONFIG_MTD_NAND_ECC_MEDIATEK=y', 'CONFIG_MTD_NAND_MTK=y'):
        if symbol not in config_text:
            config_text += '\n' + symbol
    kernel_config.write_text(config_text.rstrip() + '\n')
    image.write_text(original.rstrip() + '\n\n' + (BOARD / 'image.mk').read_text())
    platform = tree / 'target/linux/airoha/an7581/base-files/lib/upgrade/platform.sh'
    platform_text = platform.read_text()
    upgrade_anchor = '\t\tnokia,xg-040g-md-ubi|\\\n\t\tquantum,q1000k-ubi)'
    if platform_text.count(upgrade_anchor) != 1:
        raise SystemExit('AN7581 upgrade dispatch changed; review HG FIT upgrade path')
    platform_text = platform_text.replace(upgrade_anchor, '\t\tfiberhome,hg5585f-cu|\\\n' + upgrade_anchor)
    platform.write_text(platform_text)
    print('Installed HG5585F CU LAN defaults, DTS, factory UBI layout and image profile')


if __name__ == '__main__':
    main()
