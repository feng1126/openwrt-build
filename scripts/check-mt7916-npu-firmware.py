#!/usr/bin/env python3
"""Check known MT7916 firmware command semantics without running firmware.

Exit 2 means full WLAN offload must remain unverified/disabled. This checker
never claims that an unknown image implements a safe quiescence protocol.
Offsets below are file offsets, not host MMIO addresses.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct


KNOWN_CODE = {
    'd74aa2f81214fda24725529a6000bb05c22c2da6f40dfd63f0c20ef067db08af': 'stock',
    'ca43154ae531139f20dd320757b6e757eb7e4df312531d345721d84a4b817b34': 'length-guard',
    '1647724e5886faec6aae0dd721fc537043900e8cd54a0edab032cd91abc52426': 'pipeline-order',
    'c2ac0920cf8ba5cf9a3168335ab0557d04cf83afc5090b40afaff207c3140339': 'enqueue-lock',
}
KNOWN_DATA = '11013d492120f406586413bad2689305f2713da2f0ebdde21feaf03fc93b0e3a'


def inspect(code: bytes, data: bytes) -> dict:
    code_hash = hashlib.sha256(code).hexdigest()
    data_hash = hashlib.sha256(data).hexdigest()
    result = {
        'code_sha256': code_hash,
        'data_sha256': data_hash,
        'profile': KNOWN_CODE.get(code_hash, 'unknown'),
        'full_offload_ready': False,
        'status': 'unverified_firmware',
    }
    if code_hash not in KNOWN_CODE or data_hash != KNOWN_DATA:
        result['reason'] = 'Unknown firmware pair; command ABI and quiescence are not established.'
        return result

    # SET_WAIT dispatch table in the companion data image. Check the command
    # mapping before attributing instruction bytes to a particular command.
    expected_handlers = {2: 0x84009FA0, 13: 0x8400A31A, 27: 0x8400A124}
    for command, handler in expected_handlers.items():
        assert struct.unpack_from('<I', data, 0x108 + 4 * command)[0] == handler

    # CMD 2: c.li a0,1; c.ret. It does not inspect the requested value.
    assert code[0x9FA0:0x9FA4] == bytes.fromhex('05458280')
    # CMD 27's handler invokes a wrapper which only prints the unsupported
    # message, then returns success. Do not treat that success as DMA stopped.
    assert code[0xA124:0xA158] == bytes.fromhex(
        '411122c400411306001097d500009385e5193d88a28617d500001305a52f'
        '06c6ef900fd22285eff04fddb2402244054541018280')
    assert code[0x971E:0x9738] == bytes.fromhex(
        '0566130646fb97d500009385c50617d500001305057a6f901ff3')
    assert code[0x16ECC:0x16ECC + 30].startswith(b'%s L%d not support on 791X\n\0')
    # CMD 13 reads interfaceID, not the payload, and the callee stores a fixed
    # byte 1. Thus sending a zero payload is not a validated PCIe-stop request.
    assert code[0xA31A:0xA32E] == bytes.fromhex(
        '0841411106c63d89eff04f92b240054541018280')
    assert code[0x9446:0x945C] == bytes.fromhex(
        '854763eaa70017a78fba130747203a952300f5008280')

    result.update({
        'status': 'blocked_unverified_quiescence',
        'checks': {
            'set_wait_npu_init_done': {
                'command': 2, 'handler': '0x9fa0',
                'effect': 'returns success without inspecting payload',
            },
            'set_wait_pcie_state': {
                'command': 13, 'handler': '0xa31a', 'callee': '0x9446',
                'effect': 'ignores payload and sets the selected interface flag to one',
            },
            'set_wait_inode_stop_action': {
                'command': 27, 'handler': '0xa124', 'callee': '0x971e',
                'effect': 'prints not support on 791X and returns success',
            },
        },
        'reason': 'These acknowledgements do not establish WLAN DMA quiescence.',
        'scope': 'This does not prove that no alternative hardware-specific stop sequence exists.',
    })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code', type=Path)
    parser.add_argument('data', type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(args.code.read_bytes(), args.data.read_bytes()), indent=2))
    raise SystemExit(2)


if __name__ == '__main__':
    main()
