#!/usr/bin/env python3
"""Replay the CI Airoha stack on pristine Linux sources, including HG PPE."""
from pathlib import Path
import argparse,subprocess,tempfile

ROOT=Path(__file__).resolve().parents[1]
CI_REVISION='218fac3ebf7d68c9277de724252215edafa3085f'
OFFLOAD='include/linux/soc/airoha/airoha_offload.h'

def sections(text):
    lines=text.splitlines(True)
    starts=[i for i,line in enumerate(lines) if line.startswith(('--- a/','--- /dev/null'))]
    selected=''
    for n,start in enumerate(starts):
        name=lines[start+1].strip()[6:]
        if not (name.startswith('drivers/net/ethernet/airoha/') or name in (OFFLOAD,'include/linux/airoha-eth.h')):
            continue
        end=starts[n+1] if n+1<len(starts) else len(lines)
        chunk=lines[start:end]
        for j,line in enumerate(chunk[2:],2):
            if line.startswith(('diff --git ','-- \n')):
                chunk=chunk[:j]
                break
        selected+=''.join(chunk)
    return selected

def stack(openwrt):
    paths=subprocess.check_output(['git','-C',str(openwrt),'ls-tree','-r','--name-only',CI_REVISION,'target/linux/airoha/patches-6.18'],text=True).splitlines()
    patches={Path(p).name:subprocess.check_output(['git','-C',str(openwrt),'show',CI_REVISION+':'+p],text=True) for p in paths if p.endswith('.patch')}
    for directory in ['patches/pon/overlay/target/linux/airoha/patches-6.18','patches/hg5585f-cu/kernel-patches']:
        for p in (ROOT/directory).glob('*.patch'):
            patches[p.name]=p.read_text()
    return patches

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('linux_source',type=Path,help='Pristine Linux 6.18.71 tree (only Airoha sources are copied)')
    parser.add_argument('openwrt_git',type=Path,help='Git repository containing the pinned CI commit')
    parser.add_argument('--candidate',type=Path,help='Optional replacement 932 patch for regression checks')
    args=parser.parse_args()
    patches=stack(args.openwrt_git)
    if args.candidate:
        patches['932-net-airoha-gate-and-drain-wireless-PPE-destinations.patch']=args.candidate.read_text()
    with tempfile.TemporaryDirectory(prefix='hg-airoha-stack-') as directory:
        target=Path(directory)
        sources=[p for p in (args.linux_source/'drivers/net/ethernet/airoha').iterdir() if p.suffix in ('.c','.h') or p.name in ('Makefile','Kconfig')]
        sources.append(args.linux_source/OFFLOAD)
        for source in sources:
            dest=target/source.relative_to(args.linux_source)
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(source.read_bytes())
        count=0
        for name,text in sorted(patches.items()):
            patch=sections(text)
            if not patch:
                continue
            result=subprocess.run(['patch','--batch','--fuzz=0','-p1'],input=patch,text=True,cwd=target,capture_output=True)
            if result.returncode:
                raise SystemExit(name+'\n'+result.stdout+result.stderr)
            if name.startswith('932-') and ('offset' in result.stdout or 'fuzz' in result.stdout):
                raise SystemExit('932 must match the complete CI stack exactly\n'+result.stdout)
            count+=1
        code=(target/'drivers/net/ethernet/airoha/airoha_ppe.c').read_text()
        assert 'commit:\n\ttype = airoha_ppe_foe_commit_entry' in code
        assert 'entry->l2b.ib2 : entry->bridge.ib2' in code
        print(f'PASS: {count} Airoha patches in pinned CI order, zero fuzz; 932 exact context and native L2B commit path retained')

if __name__=='__main__':
    main()
