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
    if 'KERNEL_PATCHVER:=6.18' not in config.read_text():
        raise SystemExit('HG5585F CU port requires Airoha Linux 6.18')
    original = image.read_text()
    if 'define Device/fiberhome_hg5585f-cu' in original:
        raise SystemExit('HG5585F CU already exists upstream; review before applying')
    if 'define Device/FitImageLzma' not in original:
        raise SystemExit('FIT image recipe changed; review HG5585F CU image definition')
    for board_file in sorted((BOARD / 'dts').iterdir()):
        target = dts_dir / board_file.name
        if target.exists():
            raise SystemExit(f'Board file already exists: {target}')
        shutil.copy2(board_file, target)
    image.write_text(original.rstrip() + '\n\n' + (BOARD / 'image.mk').read_text())
    print('Installed HG5585F CU DTS, factory UBI layout and image profile')


if __name__ == '__main__':
    main()
