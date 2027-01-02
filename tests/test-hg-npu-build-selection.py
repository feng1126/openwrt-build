#!/usr/bin/env python3
"""Check generated-board selection and incremental firmware inputs."""
from pathlib import Path
import subprocess,tempfile
r=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='hg-npu-select-') as tmp:
 t=Path(tmp);board=t/'target/linux/airoha/dts/an7581-fiberhome-hg5585f-common.dtsi';board.parent.mkdir(parents=True)
 original='/dts-v1/;\n&npu {\n\tstatus = "okay";\n};\n'
 board.write_text(original)
 command=['python3',str(r/'scripts/configure-hg-npu.py'),str(t)]
 subprocess.run(command,check=True,stdout=subprocess.DEVNULL)
 selected=board.read_bytes();assert b'hg_mt7916_npu_rv32.bin' in selected and b'hg_mt7916_npu_data.bin' in selected
 subprocess.run(command,check=True,stdout=subprocess.DEVNULL);assert board.read_bytes()==selected
 board.write_text(original.replace('okay','disabled'));before=board.read_bytes()
 assert subprocess.run(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode and board.read_bytes()==before
package=r/'local_packages/airoha-hg-mt7916-npu-firmware/Makefile';s=package.read_text()
for name in ['hg_npu_fw_abi.h','hg_npu_ppe_abi.h','hg_npu_ppe_packet.h']:assert name in s.split('PKG_FILE_DEPENDS:=')[1].splitlines()[0]
build=(r/'local_packages/mtkwifi/mtwifi-an7581/experimental/opennpu/build.py').read_text()
assert "'hg_ppe.c'" in build and 'CONFIG_HG_MT7916_PPE=y' in build
script=(r/'build.sh').read_text();assert 'npu_transport=${HG_NPU_TRANSPORT:-0}' in script
assert 'CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT=y' in script and 'CONFIG_PACKAGE_airoha-hg-mt7916-npu-firmware=y' in script
print('PASS: exact board selection, repeatability, unexpected-node refusal, firmware ABI/cache inputs and explicit experimental build selection')
