"""Reproduce the legacy FOE failure and test HG's actual make-option isolation."""
from pathlib import Path
import hashlib
import os
import re
import shlex
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
package = repo / 'local_packages/mtkwifi/mtwifi-an7581'
recipe = (package / 'Makefile').read_text()
archive = Path(sys.argv[1]).resolve()
expected = re.search(r'^PKG_HASH:=(\w+)$', recipe, re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected
chunk = recipe.split('MTWIFI_MAKE_OPTS =', 1)[1].split('\ndefine Build/Prepare', 1)[0]
options = [item for item in shlex.split(chunk.replace('\\\n', ' '))
           if item.startswith('CONFIG_')]

with tempfile.TemporaryDirectory(prefix='hg-legacy-offload-') as directory:
    root = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(root)], check=True)
    for patch in sorted((package / 'patches').glob('*.patch')):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=root, check=True, stdout=subprocess.DEVNULL)
    kbuild = (root / 'mt_wifi_ap/Makefile').read_text()
    # Use the actual vendor conditionals, including rt_txrx_hook object selection.
    start = kbuild.index('ifeq ($(CONFIG_WLAN_HOOK),y)')
    stop = kbuild.index('ifeq ($(CONFIG_MULTI_INF_SUPPORT),y)', start)
    hook = kbuild[start:stop]
    start = kbuild.index('ifeq ($(CONFIG_FAST_NAT_SUPPORT),y)')
    stop = kbuild.index('ifeq ($(CONFIG_EASY_SETUP_SUPPORT),y)', start)
    makefile = root / 'check.mk'
    makefile.write_text(hook + kbuild[start:stop] +
                        "\nall:\n\t@printf '%s\\n' '$(ccflags-y)' '$(os_objs)'\n")

    def flags(env, args=()):
        result = subprocess.run(['make', '--no-print-directory', '-f', str(makefile),
                                 *args, 'all'], env=env, capture_output=True,
                                text=True, check=True)
        return result.stdout.splitlines()

    source = (root / 'mt_wifi/os/linux/rt_linux.c').read_text()
    start = source.index('#ifdef CONFIG_FAST_NAT_SUPPORT\nVOID RtmpOsPktNatMagicTag(')
    stop = source.index('\n/*', start)
    code = root / 'nat.c'
    code.write_text('''
typedef void VOID;
struct sk_buff { unsigned char cb[64]; };
typedef struct sk_buff *PNDIS_PACKET;
#define RTPKT_TO_OSPKT(pkt) (pkt)
''' + source[start:stop])

    def compile(flags):
        return subprocess.run([os.environ.get('CC', 'cc'), '-Wall', '-Wextra',
                               '-Werror=implicit-function-declaration', *flags,
                               '-c', str(code), '-o', str(root / 'nat.o')],
                              capture_output=True, text=True)

    inherited = {**os.environ, 'CONFIG_WLAN_HOOK': 'y',
                 'CONFIG_WHNAT_SUPPORT': 'y', 'CONFIG_FAST_NAT_SUPPORT': 'n'}
    legacy, objects = flags(inherited)
    baseline = compile(shlex.split(legacy))
    assert baseline.returncode and 'FOE_TAG_PROTECT' in baseline.stderr
    assert 'rt_txrx_hook.o' in objects
    for whnat in ('y', 'm'):
        inherited.update(CONFIG_WHNAT_SUPPORT=whnat, CONFIG_FAST_NAT_SUPPORT='y')
        isolated, objects = flags(inherited, options)
        assert not isolated.strip() and 'rt_txrx_hook.o' not in objects
        fixed = compile(shlex.split(isolated))
        assert fixed.returncode == 0, fixed.stderr

print('PASS: real FOE_TAG_PROTECT failure reproduced; package options isolate inherited WHNAT y/m, fast NAT and WLAN hooks')
