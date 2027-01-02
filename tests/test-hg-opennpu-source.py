#!/usr/bin/env python3
"""Verify bundled OpenNPU provenance and optional real offline OpenWrt download."""
from pathlib import Path
import argparse,hashlib,io,json,lzma,os,re,subprocess,tarfile,tempfile

ROOT=Path(__file__).resolve().parents[1]
PACKAGE=ROOT/'local_packages/airoha-hg-mt7916-npu-firmware'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--openwrt',type=Path,help='Exercise its actual download.pl and host mkhash with network commands disabled')
    args=parser.parse_args()
    makefile=(PACKAGE/'Makefile').read_text()
    version=re.search(r'^PKG_VERSION:=(.+)$',makefile,re.M)[1]
    digest=re.search(r'^PKG_HASH:=([a-f0-9]{64})$',makefile,re.M)[1]
    name='airoha-hg-mt7916-npu-firmware-'+version
    archive=PACKAGE/'source'/(name+'.tar.xz')
    packed=archive.read_bytes()
    assert hashlib.sha256(packed).hexdigest()==digest
    assert 'PKG_SOURCE_URL:=file://$(CURDIR)/source' in makefile
    assert 'PKG_SOURCE_PROTO:=git' not in makefile and 'PKG_MIRROR_HASH:=skip' not in makefile
    manifest=json.loads((ROOT/'local_packages/mtkwifi/mtwifi-an7581/experimental/opennpu/source-sha256.json').read_text())
    seen=set()
    with tarfile.open(fileobj=io.BytesIO(lzma.decompress(packed))) as source:
        for member in source:
            path=Path(member.name)
            assert not path.is_absolute() and '..' not in path.parts and path.parts[0]==name
            if member.isdir():continue
            assert member.isfile()
            relative=str(path.relative_to(name))
            assert relative not in seen and relative in manifest['files']
            assert hashlib.sha256(source.extractfile(member).read()).hexdigest()==manifest['files'][relative]
            seen.add(relative)
    assert seen==set(manifest['files']) and 'LICENSE' in seen
    if args.openwrt:
        tree=args.openwrt.resolve()
        with tempfile.TemporaryDirectory(prefix='hg-offline-source-') as directory:
            target=Path(directory);(target/'dl').mkdir();blocked=target/'bin';blocked.mkdir();(target/'.config').write_text('')
            for tool in ['curl','wget','git','aria2c']:
                p=blocked/tool;p.write_text('#!/bin/sh\necho "Network command must not run" >&2\nexit 99\n');p.chmod(0o755)
            env={**os.environ,'TOPDIR':str(target),'MKHASH':str(tree/'staging_dir/host/bin/mkhash'),
                 'DOWNLOAD_CHECK_CERTIFICATE':'y','DOWNLOAD_TOOL_CUSTOM':'','DOWNLOAD_MIRROR':'',
                 'PATH':str(blocked)+':'+os.environ['PATH']}
            command=['perl',str(tree/'scripts/download.pl'),str(target/'dl'),archive.name,digest,archive.name,'file://'+str(PACKAGE/'source')]
            first=subprocess.run(command,env=env,text=True,capture_output=True)
            assert first.returncode==0,first.stdout+first.stderr
            assert 'Network command must not run' not in first.stdout+first.stderr
            assert 'Copying '+archive.name in first.stdout+first.stderr
            cached=target/'dl'/archive.name
            assert cached.read_bytes()==packed
            second=subprocess.run(command,env=env,text=True,capture_output=True)
            assert second.returncode==0 and 'Copying' not in second.stdout+second.stderr
            assert 'Network command must not run' not in second.stdout+second.stderr
            cached.write_bytes(b'corrupt cached archive')
            third=subprocess.run(command,env=env,text=True,capture_output=True)
            assert third.returncode!=0 and not cached.exists()
            assert 'Hash of the local file' in third.stdout+third.stderr
    print(f'PASS: pinned archive SHA256, all {len(seen)} pristine files/LICENSE, safe entries and local source URL'+
          ('; real OpenWrt downloader copy/cache/corruption rejection without network commands' if args.openwrt else ''))


if __name__=='__main__':
    main()
