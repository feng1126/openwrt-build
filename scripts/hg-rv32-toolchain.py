#!/usr/bin/env python3
"""Locate RV32 GCC, or unpack checksum-pinned Debian tools without root."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from urllib.request import urlopen

PACKAGES = {
    'aarch64': [
        ('gcc-riscv64-unknown-elf/gcc-riscv64-unknown-elf_12.2.0-14+deb12u1+11+b2_arm64.deb',
         'cba6028a9bd45ce27339843b9e7228a97bf3e8eb5ef2c03644a5f34e3de7de55', 33998696),
        ('binutils-riscv64-unknown-elf/binutils-riscv64-unknown-elf_2.40-2+4+b1_arm64.deb',
         'de11f5fd4fe8e7393a8275c78548dfb35172d69d4ac81d34b947f7e2d73f9ae7', 2548228)],
    'x86_64': [
        ('gcc-riscv64-unknown-elf/gcc-riscv64-unknown-elf_12.2.0-14+deb12u1+11+b2_amd64.deb',
         '6117b2328a58059977e04e9938fffa2016cc88a2dc0ca70d1efeeea0c7b4dace', 36994628),
        ('binutils-riscv64-unknown-elf/binutils-riscv64-unknown-elf_2.40-2+4+b1_amd64.deb',
         'e3b54bd849891b1afb83b9751efe671e35d6267ce791ea9b01205b616276021c', 2674316)]}


def valid(path, digest, size):
    return path.is_file() and path.stat().st_size == size and hashlib.sha256(path.read_bytes()).hexdigest() == digest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache', required=True, type=Path)
    a = p.parse_args()
    prefix = os.environ.get('HG_NPU_CROSS_COMPILE', 'riscv64-unknown-elf-')
    if not prefix:
        p.error('HG_NPU_CROSS_COMPILE must not be empty')
    compiler = shutil.which(prefix + 'gcc')
    if compiler:
        print(compiler.removesuffix('gcc'))
        return
    if 'HG_NPU_CROSS_COMPILE' in os.environ:
        p.error('HG_NPU_CROSS_COMPILE does not name an executable GCC')
    packages = PACKAGES.get(platform.machine())
    if not packages or not shutil.which('dpkg-deb'):
        p.error('Install bare-metal RISC-V GCC/binutils or set HG_NPU_CROSS_COMPILE')
    cache = a.cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    prefix = cache / 'root/usr/bin/riscv64-unknown-elf-'
    signature = json.dumps(packages, sort_keys=True)
    ready = cache / '.ready'
    if not ready.is_file() or ready.read_text() != signature or not Path(str(prefix) + 'gcc').is_file():
        for name, digest, size in packages:
            archive = cache / Path(name).name
            if not valid(archive, digest, size):
                temporary = archive.with_suffix('.part')
                for attempt in range(3):
                    try:
                        print('Downloading pinned RV32 tool: ' + archive.name, file=sys.stderr)
                        url = 'https://deb.debian.org/debian/pool/main/' + ('g/' if name.startswith('gcc') else 'b/') + name
                        with urlopen(url, timeout=25) as response, temporary.open('wb') as output:
                            received = 0
                            while chunk := response.read(1024 * 1024):
                                received += len(chunk)
                                if received > size:
                                    raise ValueError('Archive exceeds pinned size')
                                output.write(chunk)
                        if not valid(temporary, digest, size):
                            raise ValueError('RV32 archive checksum/size mismatch')
                        temporary.replace(archive)
                        break
                    except Exception:
                        temporary.unlink(missing_ok=True)
                        if attempt == 2:
                            raise
                        time.sleep(1)
            subprocess.run(['dpkg-deb', '--extract', str(archive), str(cache / 'root')], check=True)
        subprocess.run([str(prefix) + 'gcc', '--version'], stdout=subprocess.DEVNULL, check=True)
        ready.write_text(signature)
    print(prefix)


if __name__ == '__main__':
    main()
