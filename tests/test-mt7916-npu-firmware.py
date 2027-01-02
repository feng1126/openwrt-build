"""Known local firmware variants must not pass as safe to start/stop DMA."""
from pathlib import Path
import argparse
import importlib.util
import subprocess
import sys

repo = Path(__file__).resolve().parents[1]
package = repo / 'local_packages/airoha-en7581-mt7916-npu-firmware'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--generic-code', type=Path)
parser.add_argument('--generic-data', type=Path)
args = parser.parse_args()
if bool(args.generic_code) != bool(args.generic_data):
    parser.error('--generic-code and --generic-data are required together')


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = load(repo / 'scripts/check-mt7916-npu-firmware.py')
code_path = package / 'files/en7581_MT7916_npu_rv32.bin'
data_path = package / 'files/en7581_MT7916_npu_data.bin'
code, data = code_path.read_bytes(), data_path.read_bytes()
variants = [code]
for filename, function in [('tdma_length_guard.py', 'guard'),
                           ('pipeline_order.py', 'fix_order'),
                           ('tdma_enqueue_lock.py', 'serialize_enqueue')]:
    code = getattr(load(package / 'tools' / filename), function)(code)
    variants.append(code)
for code in variants:
    result = checker.inspect(code, data)
    assert result['status'] == 'blocked_unverified_quiescence'
    assert result['full_offload_ready'] is False
    assert len(result['checks']) == 5
    assert result['checks']['mt76_stop_handshake']['set_command'] == 24
    assert result['checks']['mt76_stop_handshake']['get_command'] == 0
    tx = result['checks']['legacy_host_tx_setup']
    assert tx['implemented'] is False
    assert set(tx['commands']) == {'19', '20', '21', '22', '23'}

for bad_code, bad_data in [(b'', data), (code[:12], data),
                           (code[:-1] + bytes([code[-1] ^ 1]), data),
                           (code, data[:-1]), (code, b'')]:
    result = checker.inspect(bad_code, bad_data)
    assert result['status'] == 'unverified_firmware'
    assert result['full_offload_ready'] is False

process = subprocess.run([sys.executable, str(repo / 'scripts/check-mt7916-npu-firmware.py'),
                          str(code_path), str(data_path)], capture_output=True, text=True)
assert process.returncode == 2 and 'blocked_unverified_quiescence' in process.stdout
print('PASS: stock and all three local firmware patches retain unsupported/no-op acknowledgements; unknown pairs remain unverified')
if args.generic_code:
    code = args.generic_code.read_bytes()
    data = args.generic_data.read_bytes()
    result = checker.inspect(code, data)
    assert result['status'] == 'unverified_mt7916_datapath'
    assert result['profile'] == 'generic-7.3' and not result['full_offload_ready']
    assert result['checks']['mt76_stop_handshake']['stop_selector'] == 4
    assert result['checks']['mt76_stop_handshake']['finish_selector'] == 6
    for bad_code, bad_data in [(code[:-1], data), (code, data[:-1]), (code, b'')]:
        result = checker.inspect(bad_code, bad_data)
        assert result['status'] == 'unverified_firmware' and not result['full_offload_ready']
    print('PASS: generic firmware contains the mt76 stop dispatch; MT7916 compatibility remains unverified')
