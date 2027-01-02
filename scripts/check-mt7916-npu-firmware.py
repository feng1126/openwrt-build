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
GENERIC_CODE = '6e7b9cb9769398d5c0a603d758626719ee83610e0dd2a5bc0b66258e2ad1057f'
GENERIC_DATA = '0e742e7bef0d8f4c1537d7c17de9b601274e42b18660dfde6deba81ac395c761'


def inspect_generic(code: bytes, data: bytes, result: dict) -> dict:
    # The current generic image contains mt76's actual SET24/GET0 stop ABI.
    # Presence of this ABI is not MT7916 RX/TX or hardware quiescence proof.
    assert struct.unpack_from('<I', data, 0x148 + 24 * 4)[0] == 0x8400E9C8
    assert struct.unpack_from('<I', data, 0x118)[0] == 0x8400ED54
    assert code[0xE9C8:0xE9E6] == bytes.fromhex(
        '1c415849144950450c45411113f5f70006c6ef703f8cb240054541018280')
    table = 0x19DDC
    assert table + struct.unpack_from('<i', code, table + 4 * 4)[0] == 0x6436
    assert table + struct.unpack_from('<i', code, table + 6 * 4)[0] == 0x62BA
    assert code[0xED54:0xED70] == bytes.fromhex(
        '411122c42a84084106c63d89ef60dfdb08c4b2402244054541018280')
    assert code[0x5B2E:0x5B4A] == bytes.fromhex(
        '8d47631df50097e78fba938747c817e58fba0345a5c89c435d8d8280')
    result.update({
        'profile': 'generic-7.3',
        'status': 'unverified_mt7916_datapath',
        'checks': {
            'mt76_stop_handshake': {
                'set_command': 24, 'get_command': 0,
                'set_handler': '0xe9c8', 'set_callee': '0x629c',
                'stop_selector': 4, 'stop_target': '0x6436',
                'finish_selector': 6, 'finish_target': '0x62ba',
                'get_handler': '0xed54', 'get_callee': '0x5b1c', 'get_selector': 3,
                'effect': 'contains the selector dispatch and status reads used by upstream mt76',
            },
        },
        'reason': 'The mt76 stop ABI exists, but MT7916 TXWI/token/RX and stop semantics remain unverified.',
        'scope': 'Offline file inspection only; does not prove running firmware identity or safe MT7916 DMA takeover.',
    })
    return result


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
    if code_hash == GENERIC_CODE and data_hash == GENERIC_DATA:
        return inspect_generic(code, data, result)
    if code_hash not in KNOWN_CODE or data_hash != KNOWN_DATA:
        result['reason'] = 'Unknown firmware pair; command ABI and quiescence are not established.'
        return result

    # SET_WAIT dispatch table in the companion data image. Check the command
    # mapping before attributing instruction bytes to a particular command.
    expected_handlers = {2: 0x84009FA0, 13: 0x8400A31A,
                         19: 0x8400A072, 20: 0x8400A03C,
                         21: 0x84009FDE, 22: 0x84009FC8,
                         23: 0x84009FB6,
                         24: 0x8400A088, 27: 0x8400A124}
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
    # mt76 actually stops through SET24 ifindex4/6, polling GET0 ifindex3.
    # This old MT7916 image does NOT implement those semantics: SET24's
    # callee prints unsupported; the GET0 callee logs then returns zero.
    # Thus an immediate zero status is not proof of a successful drain.
    assert code[0xA088:0xA0A6] == bytes.fromhex(
        '1c415849144950450c45411113f5f70006c6eff02fedb240054541018280')
    assert code[0x976C:0x9786] == bytes.fromhex(
        '0566130676fc97d500009385a50717d50000130525756f903fee')
    assert struct.unpack_from('<I', data, 0xDC)[0] == 0x8400A396
    assert code[0xA396:0xA3B2] == bytes.fromhex(
        '411122c42a84084106c63d89eff02f8108c4b2402244054541018280')
    assert code[0x93D4:0x93DA] == bytes.fromhex('014541018280')

    # SDK TX setup requests reach five consecutive c.ret stubs. ACK=1 is
    # not evidence that a TX ring, buffer pool or TX-free ring was installed.
    # This limitation is independent of the missing stop/drain protocol.
    tx_handlers = {
        19: (0xA072, 0x9786, '0c4108454111bd8906c6eff0aff0b240054541018280'),
        20: (0xA03C, 0x9788,
             '10411445411122c497d50000938585232a843d8a17d5000013054537'
             '06c6ef90afe00c400844bd89eff04ff2b2402244054541018280'),
        21: (0x9FDE, 0x978A, '0c4108454111bd8906c6eff02ffab240054541018280'),
        22: (0x9FC8, 0x978C, '0c4108454111bd8906c6eff0affbb240054541018280'),
        23: (0x9FB6, 0x978E, '0845411106c6eff02ffdb240054541018280'),
    }
    for handler, callee, expected in tx_handlers.values():
        expected = bytes.fromhex(expected)
        assert code[handler:handler + len(expected)] == expected
        assert code[callee:callee + 2] == bytes.fromhex('8280')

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
            'mt76_stop_handshake': {
                'set_command': 24, 'set_handler': '0xa088', 'set_callee': '0x976c',
                'get_command': 0, 'get_handler': '0xa396', 'get_callee': '0x93b4',
                'effect': 'SET24 unsupported; GET0 returns zero without validating a stop',
            },
            'legacy_host_tx_setup': {
                'implemented': False,
                'commands': {
                    str(command): {'handler': hex(handler), 'callee': hex(callee)}
                    for command, (handler, callee, _) in tx_handlers.items()
                },
                'effect': 'TX ring, descriptor, buffer, TX-done and packet-pool setup call empty functions and return success',
            },
        },
        'reason': 'The legacy host-TX setup is unimplemented, and acknowledgements do not establish WLAN DMA quiescence.',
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
