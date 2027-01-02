#!/usr/bin/env python3
"""Build the pinned HG experimental RV32 firmware without installing it."""
from pathlib import Path
import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile

REVISION = '7d2e33b7795106561066906ac3e299ab6791ff1b'
EXPERIMENTAL = Path(__file__).resolve().parent.parent


def archive_sources(source, destination):
    # Build committed source, never dirty files or stale objects in a checkout.
    data = subprocess.check_output(['git', '-C', str(source), 'archive', REVISION])
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive.getmembers():
            if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                raise ValueError(f'Unsupported source archive entry: {member.name}')
            path = Path(member.name)
            if path.is_absolute() or '..' in path.parts:
                raise ValueError('Unsafe source path')
        archive.extractall(destination)


def libgcc32(compiler):
    errors = []
    for arch in ['rv32imc_zicsr_zifencei', 'rv32im']:
        path = Path(subprocess.check_output([compiler, f'-march={arch}', '-mabi=ilp32',
                                            '-print-libgcc-file-name'], text=True).strip())
        # Some GNU multilib installations select RV64 for rv32imc with extra
        # extensions. A plain rv32im soft-float library is compatible with it.
        ar = compiler.removesuffix('gcc') + 'ar'
        members = subprocess.check_output([ar, 't', str(path)], text=True).splitlines()
        for member in members:
            data = subprocess.check_output([ar, 'p', str(path), member])
            if data[:4] == b'\x7fELF':
                if data[4:6] == b'\x01\x01' and int.from_bytes(data[18:20], 'little') == 243:
                    return path
                break
        errors.append(str(path))
    raise ValueError(f'No RV32 little-endian RISC-V libgcc found: {errors}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source_args = parser.add_mutually_exclusive_group(required=True)
    source_args.add_argument('--source-tree', type=Path,
                             help='OpenNPU Git checkout containing the pinned commit')
    source_args.add_argument('--source-directory', type=Path,
                             help='Exported pristine source; every pinned file is verified')
    parser.add_argument('--cross-compile', default=os.environ.get('HG_NPU_CROSS_COMPILE', 'riscv64-unknown-elf-'))
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--jobs', default=4, type=int)
    parser.add_argument('--artifact-dir', type=Path)
    args = parser.parse_args()
    if not 1 <= args.jobs <= 64:
        parser.error('--jobs must be between 1 and 64')
    compiler = shutil.which(args.cross_compile + 'gcc')
    if not compiler:
        parser.error('Bare-metal RV32 GCC missing; install gcc-riscv64-unknown-elf and binutils-riscv64-unknown-elf, or specify --cross-compile')
    runtime = libgcc32(compiler)
    args.output.mkdir(parents=True, exist_ok=True)
    build = Path(tempfile.mkdtemp(prefix='hg-opennpu-', dir=args.output.resolve()))
    if args.source_tree:
        archive_sources(args.source_tree.resolve(), build)
    else:
        source = args.source_directory.resolve()
        manifest = json.loads((EXPERIMENTAL / 'opennpu/source-sha256.json').read_text())
        for name, expected in manifest['files'].items():
            path = source / name
            if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError(f'Pinned source mismatch: {name}')
            target = build / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    for patch in sorted((EXPERIMENTAL / 'opennpu/patches').glob('*.patch')):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)], cwd=build, check=True)
    for name in ['hg_gate.h', 'hg_control.c', 'hg_tx.c', 'hg_rx.c', 'hg_ppe.c']:
        destination = build / ('includes/wifi' if name.endswith('.h') else 'src/wifi') / name
        shutil.copy2(EXPERIMENTAL / 'opennpu/files' / name, destination)
    for name in ['hg_npu_fw_abi.h', 'hg_npu_ppe_abi.h', 'hg_npu_ppe_packet.h']:
        shutil.copy2(EXPERIMENTAL / 'airoha-rx' / name, build / 'includes/wifi' / name)
    with (build / 'build.log').open('w') as log:
        def make(*targets):
            subprocess.run(['make', *targets], cwd=build, check=True, stdout=log, stderr=subprocess.STDOUT)
        make('an7581_mt7916_defconfig')
        with (build / '.config').open('a') as config:
            config.write('\nCONFIG_HG_MT7916_TRANSPORT=y\nCONFIG_HG_MT7916_PPE=y\n')
        make('olddefconfig')
        make(f'-j{args.jobs}', f'CROSS_COMPILE={args.cross_compile}', f'LIBGCC={runtime}',
             f'GITREV={REVISION}-hg', 'all')
    images = {}
    for name in ['an7581_mt7916_npu_rv32.bin', 'an7581_mt7916_npu_data.bin']:
        path = build / 'firmwares' / name
        images[name] = {'bytes': path.stat().st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    patches = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted((EXPERIMENTAL / 'opennpu/patches').glob('*.patch'))}
    result = {'source_commit': REVISION, 'patches': patches, 'images': images,
              'libgcc': str(runtime), 'full_offload_ready': False,
              'scope': 'HG matched RX/TX and primary-AP PPE wireless firmware; full target build and hardware validation pending',
              'overlay_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in sorted((EXPERIMENTAL / 'opennpu/files').iterdir())},
              'abi_sha256': {name: hashlib.sha256((EXPERIMENTAL / 'airoha-rx' / name).read_bytes()).hexdigest() for name in ['hg_npu_fw_abi.h', 'hg_npu_ppe_abi.h', 'hg_npu_ppe_packet.h']}}
    (build / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n')
    if args.artifact_dir:
        args.artifact_dir.mkdir(parents=True, exist_ok=True)
        for name in images:
            shutil.copy2(build / 'firmwares' / name, args.artifact_dir / name)
        shutil.copy2(build / 'RESULT.json', args.artifact_dir / 'RESULT.json')
    print(build)
    print('RV32 build and image layout checks passed; firmware was not installed.')


if __name__ == '__main__':
    main()
