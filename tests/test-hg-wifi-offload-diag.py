"""Exercise bounded, passive collection with old/new drivers and missing files."""
from pathlib import Path
import os
import subprocess
import tempfile

repo = Path(__file__).resolve().parents[1]
files = repo / 'local_packages/mtkwifi/mtwifi-an7581/files'

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)

    def write(name, data):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    write('sys/firmware/devicetree/base/compatible', b'fiberhome,hg5585f-cu\0')
    write('sys/firmware/devicetree/base/soc/npu@1e900000/memory-region-names', b'binary\0')
    write('proc/sys/kernel/osrelease', b'6.18.71\n')
    write('proc/uptime', b'15.10 22.20\n')
    write('proc/softirqs', b'NET_RX: 22 33\nNET_TX: 4 8\nTIMER: 99 99\n')
    write('proc/interrupts', b'1: 9 0 GIC airoha-npu-mbox\n2: 3 5 GIC timer\n')
    write('sys/class/net/ra0/statistics/rx_bytes', b'12345\n')
    write('sys/bus/pci/devices/0001:01:00.0/vendor', b'0x14c3\n')
    write('sys/bus/pci/devices/0001:01:00.0/device', b'0x7906\n')
    write('lib/firmware/airoha/en7581_MT7916_npu_data.bin', b'known-data')
    env = {**os.environ, 'HG_OFFLOAD_ROOT': str(root),
           'HG_OFFLOAD_PREFLIGHT': str(files / 'hg-wifi-offload-preflight')}

    def run(*args, expected=0):
        process = subprocess.run(['sh', str(files / 'hg-wifi-offload-diag'), *args],
                                 env=env, capture_output=True, text=True)
        assert process.returncode == expected, process
        return process.stdout

    data = run()
    assert 'result=not_verified' in data and 'driver_diag_abi=unknown' in data
    assert 'net.ra0.rx_bytes=12345' in data and 'net.ra0.tx_bytes=unknown' in data
    assert 'softirq.NET_RX:' in data and 'irq.1:' in data
    assert 'TIMER:' not in data and 'GIC timer' not in data
    assert 'installed_firmware_sha256.en7581_MT7916_npu_data.bin=' in data
    assert 'irq:unknown' in data
    write('proc/interrupts', b'1: 9 0 GIC airoha-npu-mbox\n'
          b'45: 23 0 GIC hg-mtwifi-npu\n46: 7 0 GIC mt7915-npu-rx\n')
    data = run()
    assert 'wlan_npu_irq_handlers=2' in data
    assert 'irq.45:' in data and 'hg-mtwifi-npu' in data and 'irq.46:' in data
    assert 'diagnostic_driver_not_running' in run('--driver', expected=2)
    for args in [('--samples', '0', '1'), ('--samples', '61', '1'),
                 ('--samples', '1', '0'), ('--samples', '1', '61'),
                 ('--samples', '01', '1'), ('--samples', '1;false', '1'),
                 ('--samples',), ('status', 'extra'), ('bogus',)]:
        run(*args, expected=2)
    assert run('--samples', '1', '1').count('sample=') == 1
    write('sys/module/mt_wifi/parameters/hg_npu_diag_abi', b'rx-bridge-v1-no-dma-handoff\n')
    assert 'driver_diag_abi=rx-bridge-v1-no-dma-handoff' in run('status')
    run('--driver', expected=2)  # Fixture roots must never invoke the host iwpriv.
    write('sys/module/mt_wifi/parameters/hg_npu_diag_abi', b'hg-rx-tx-transport-v1\n')
    write('lib/firmware/airoha/hg_mt7916_npu_rv32.bin', b'firmware-test')
    write('lib/firmware/airoha/hg_mt7916_npu_data.bin', b'data-test')
    data = run('status')
    assert 'hg_transport_firmware_installed=yes' in data
    assert 'installed_firmware_sha256.hg_mt7916_npu_rv32.bin=' in data
    assert 'driver_transport_enable=' in data and 'driver_transport_poisoned=' in data
    run('--driver', expected=2)
    write('sys/firmware/devicetree/base/compatible', b'other,board\0')
    assert 'unsupported_board' in run(expected=2)

print('PASS: passive snapshots, missing/old drivers, firmware hashes, bounded samples, board gate')
