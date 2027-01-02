#!/usr/bin/env python3
"""Select the matched HG firmware in a generated OpenWrt board only."""
from pathlib import Path
import argparse

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('source', type=Path)
a = p.parse_args()
board = a.source / 'target/linux/airoha/dts/an7581-fiberhome-hg5585f-common.dtsi'
s = board.read_text()
anchor = '&npu {\n\tstatus = "okay";\n};'
replacement = '&npu {\n\tfirmware-name = "airoha/hg_mt7916_npu_rv32.bin",\n\t\t"airoha/hg_mt7916_npu_data.bin";\n\tstatus = "okay";\n};'
if replacement not in s:
    if s.count(anchor) != 1:
        raise SystemExit('HG NPU board node changed; refusing firmware selection')
    board.write_text(s.replace(anchor, replacement))
print('HG board selects matched source-built MT7916 RX/TX transport firmware')
