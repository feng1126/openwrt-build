#!/usr/bin/env python3
"""Apply vendor patches and execute the actual stale-PS probe policy."""
from pathlib import Path
import hashlib, re, subprocess, sys, tarfile, tempfile
root = Path(__file__).resolve().parents[1]
pkg = root / 'local_packages/mtkwifi/mtwifi-an7581'
archive = Path(sys.argv[1]).resolve()
expected = re.search(r'^PKG_HASH:=(\w+)$', (pkg / 'Makefile').read_text(), re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected
with tempfile.TemporaryDirectory(prefix='mtwifi-freshness-') as directory:
    work = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(work)], check=True)
    for patch in sorted((pkg / 'patches').glob('*.patch')):
        subprocess.run(['patch', '-s', '-p1', '-i', str(patch)], cwd=work, check=True)
    source = (work / 'mt_wifi/embedded/ap/ap.c').read_text()
    fn = re.search(r'static inline int hg_ps_sta_unresponsive\(.*?\n\}', source, re.S)[0]
    test = '#include <assert.h>\n' + fn + r'''
int main(void) {
 assert(hg_ps_sta_unresponsive(120, 15, 1, 2, 0, 20, 20));
 /* No traffic, without evidence, does not mean a sleeping station is dead. */
 assert(!hg_ps_sta_unresponsive(900, 15, 0, 0, 0, 0, 20));
 assert(!hg_ps_sta_unresponsive(120, 0, 1, 2, 0, 20, 20));
 assert(!hg_ps_sta_unresponsive(59, 15, 1, 2, 0, 20, 20));
 assert(!hg_ps_sta_unresponsive(120, 15, 1, 0, 0, 20, 20));
 assert(!hg_ps_sta_unresponsive(120, 15, 1, 2, 1, 20, 20));
 assert(!hg_ps_sta_unresponsive(120, 15, 1, 2, 0, 19, 20));
 assert(!hg_ps_sta_unresponsive(120, 15, 1, 2, 0, 2, 0));
 assert(hg_ps_sta_unresponsive(120, 15, 1, 2, 0, 3, 0));
}
'''
    (work / 'test.c').write_text(test)
    subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', str(work / 'test.c'), '-o', str(work / 'test')], check=True)
    subprocess.run([str(work / 'test')], check=True)
    # Exercise the actual preprocessor guards for TWT and legacy PS builds.
    start = source.index('/* 2. delete those MAC entry that has been idle for a long time */')
    start = source.index('if (pEntry->NoDataIdleCount > (sta_idle_timeout', start)
    end = source.index('"STA-"MACSTR" had left', start)
    guards = re.findall(r'#if defined\(DOT11_HE_AX\) && defined\(WIFI_TWT_SUPPORT\).*?\n#endif\n\s*\{', source[start:end], re.S)
    assert len(guards) == 2
    for guard in guards:
        guard = guard.rsplit('{', 1)[0]
        text = guard + '\nreturn 1;\nreturn 0;\n'
        for defines in [[], ['-DRACTRL_FW_OFFLOAD_SUPPORT'], ['-DRACTRL_FW_OFFLOAD_SUPPORT', '-DDOT11_HE_AX', '-DWIFI_TWT_SUPPORT']]:
            result = subprocess.check_output(['cc', '-E', '-P', '-x', 'c', *defines, '-'], input=text, text=True)
            if '-DWIFI_TWT_SUPPORT' in defines:
                assert 'twt_flow_id_bitmap == 0' in result
            elif '-DRACTRL_FW_OFFLOAD_SUPPORT' in defines:
                assert 'hg_ps_sta_unresponsive' in result
            else:
                assert 'PsMode != PWR_SAVE' in result and 'hg_ps_sta_unresponsive' not in result
    assert '(sta_idle_timeout * 1024) / 1000' in source
print('Vendor patch chain and association freshness policy passed')
