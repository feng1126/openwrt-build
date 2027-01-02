#!/usr/bin/env python3
"""Export the pinned, unmodified OpenNPU sources as a checked local tarball."""
from pathlib import Path
import argparse,hashlib,io,json,lzma,subprocess,tarfile

ROOT=Path(__file__).resolve().parents[1]
REVISION='7d2e33b7795106561066906ac3e299ab6791ff1b'
VERSION='2026.11.16~7d2e33b7'
SUBDIR='airoha-hg-mt7916-npu-firmware-'+VERSION


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_git',type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'local_packages/airoha-hg-mt7916-npu-firmware/source'/(SUBDIR+'.tar.xz'))
    args=parser.parse_args()
    manifest=json.loads((ROOT/'local_packages/mtkwifi/mtwifi-an7581/experimental/opennpu/source-sha256.json').read_text())
    raw=subprocess.check_output(['git','-C',str(args.source_git),'archive','--format=tar','--prefix='+SUBDIR+'/',REVISION])
    found=set()
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive:
            path=Path(member.name)
            if path.is_absolute() or '..' in path.parts or path.parts[0]!=SUBDIR:
                raise ValueError('Unsafe source archive path')
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError('Source archive contains a link or special file')
            name=str(path.relative_to(SUBDIR))
            if name in found or name not in manifest['files']:
                raise ValueError('Unexpected source entry: '+name)
            data=archive.extractfile(member).read()
            if hashlib.sha256(data).hexdigest()!=manifest['files'][name]:
                raise ValueError('Pinned source mismatch: '+name)
            found.add(name)
    if found!=set(manifest['files']):
        raise ValueError('Incomplete pinned source archive')
    packed=lzma.compress(raw,format=lzma.FORMAT_XZ,preset=6)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    temporary=args.output.with_suffix(args.output.suffix+'.tmp')
    temporary.write_bytes(packed)
    temporary.replace(args.output)
    print(f'{hashlib.sha256(packed).hexdigest()}  {args.output.name} ({len(packed)} bytes; {len(found)} verified source files)')


if __name__=='__main__':
    main()
