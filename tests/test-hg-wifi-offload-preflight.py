"""Exercise read-only detection against distinct board/firmware/IRQ states."""
from pathlib import Path
import os
import re
import subprocess
import tempfile

script = Path(__file__).resolve().parents[1] / 'scripts/hg-wifi-offload-preflight.sh'

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    dt = root / 'sys/firmware/devicetree/base'
    npu = dt / 'soc/npu@1e900000'
    npu.mkdir(parents=True)
    (root / 'proc').mkdir()
    irq = root / 'proc/interrupts'
    irq.write_text('31: 100 0 GIC airoha-npu-mbox\n32: 0 0 GIC airoha-npu-wdt\n')

    def run(expected=0):
        result = subprocess.run(['sh', str(script)], capture_output=True, text=True,
                                env={**os.environ, 'HG_OFFLOAD_ROOT': str(root)})
        assert result.returncode == expected, result
        return dict(line.split('=', 1) for line in result.stdout.splitlines())

    assert run(2)['result'] == 'unsupported_board'
    (dt / 'compatible').write_bytes(b'fiberhome,hg5585f-cu\0airoha,en7581\0')
    (npu / 'memory-region-names').write_bytes(b'binary\0')
    (root / 'sys/module/mt_wifi').mkdir(parents=True)
    d = run()
    assert d['firmware_selection'] == 'driver_default'
    assert d['memory_regions'] == 'binary'
    assert d['wifi_driver'] == 'mt_wifi'
    assert d['wlan_npu_irq_handlers'] == '0'
    assert d['npu_driver_bound'] == 'no'
    assert d['mt7916_firmware_installed'] == 'no'

    fw = root / 'lib/firmware/airoha'
    fw.mkdir(parents=True)
    for name in ['en7581_MT7916_npu_rv32.bin', 'en7581_MT7916_npu_data.bin']:
        (fw / name).touch()
    driver = root / 'sys/bus/platform/drivers/airoha-npu'
    driver.mkdir(parents=True)
    (driver / '1e900000.npu').symlink_to(npu, target_is_directory=True)
    d = run()
    assert d['mt7916_firmware_installed'] == 'yes'
    assert d['npu_driver_bound'] == 'yes'
    assert d['firmware_selection'] == 'driver_default'
    assert d['result'] == 'not_verified'  # Files alone never mean active offload.

    (npu / 'firmware-name').write_bytes(
        b'airoha/en7581_MT7916_npu_rv32.bin\0airoha/en7581_MT7916_npu_data.bin\0')
    (npu / 'memory-region-names').write_bytes(b'binary\0pkt\0tx-pkt\0tx-bufid\0ba\0')
    irq.write_text(irq.read_text() + '45: 123 0 GIC mt76-npu.0\n46: 32 0 GIC mt76-npu.1\n')
    d = run()
    assert d['firmware_selection'] == 'device_tree'
    assert d['wlan_npu_irq_handlers'] == '2'
    assert d['result'] == 'not_verified'  # IRQ registration is not forwarding evidence.
    assert d['memory_regions'] == 'binary,pkt,tx-pkt,tx-bufid,ba'
    # Use the actual request_irq name, not a made-up dotted name. Shared
    # IRQ lines may have comma-separated action names and count only once.
    backend = script.parents[1] / 'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx/hg_npu_backend.c'
    name = re.search(r'IRQF_SHARED, "([^"]+)"', backend.read_text())[1]
    irq.write_text('31: 100 0 GIC airoha-npu-mbox\n'
                   f'45: 123 0 GIC {name}\n'
                   f'46: 32 0 GIC unrelated, {name}\n'
                   '47: 9 0 GIC mt7915-npu-rx\n'
                   '48: 4 0 GIC not-hg-mtwifi-npu\n')
    assert run()['wlan_npu_irq_handlers'] == '3'
    (dt / 'compatible').write_bytes(b'other,board\0')
    assert run(2)['result'] == 'unsupported_board'

print('PASS: board gate, firmware selection, files versus active state, IRQ filtering')
