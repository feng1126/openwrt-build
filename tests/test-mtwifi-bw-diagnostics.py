#!/usr/bin/env python3
"""Apply the trial patches and exercise the actual bounded IE diagnostics."""
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
package = repo / 'local_packages/mtkwifi/mtwifi-an7581'
archive = Path(sys.argv[1]).resolve()
expected = re.search(r'^PKG_HASH:=(\w+)$', (package / 'Makefile').read_text(), re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(root)], check=True)
    for patch in sorted((package / 'patches').glob('*.patch')):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=root, check=True)
    include = root / 'linux'
    include.mkdir()
    (include / 'ratelimit.h').write_text('''
#define HZ 100
#define DEFINE_RATELIMIT_STATE(name, interval, burst) int name = burst
static inline int __ratelimit(int *state) { (void)state; return allowed; }
''')
    source = root / 'test.c'
    source.write_text(r'''
#include <assert.h>
#include <stdbool.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#define READ_ONCE(x) (x)
bool hg_bw_debug;
static int allowed = 1, raw, ht, he, end, malformed, ht40, intolerant, he40;
static void record(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    if (strstr(fmt, "stage=assoc-ht-wire")) {
        ht++; (void)va_arg(ap, unsigned); (void)va_arg(ap, int);
        (void)va_arg(ap, const unsigned char *);
        ht40 = va_arg(ap, int); intolerant = va_arg(ap, int);
    } else if (strstr(fmt, "stage=assoc-he-wire")) {
        he++; (void)va_arg(ap, unsigned);
        (void)va_arg(ap, const unsigned char *);
        (void)va_arg(ap, const unsigned char *);
        (void)va_arg(ap, int); he40 = va_arg(ap, int);
    } else if (strstr(fmt, "malformed")) malformed++;
    else if (strstr(fmt, "stage=assoc-wire-end")) end++;
    else if (strstr(fmt, "stage=assoc-wire ")) raw++;
    va_end(ap);
}
#define pr_info record
#include "mt_wifi/embedded/include/hg_bw_diag.h"
static void reset(void) { raw = ht = he = end = malformed = 0; }
int main(void) {
    unsigned char f[64] = {0};
    unsigned char target[] = {0x6a,0x80,0xc8,0x4d,0x6e,0x0b};
    memcpy(f + 10, target, 6);
    f[28] = 45; f[29] = 2; f[30] = 2; f[31] = 0x40;
    f[32] = 255; f[33] = 18; f[34] = 35; f[41] = 2;
    hg_bw_diag_assoc(f, 52, false);
    assert(raw == 0 && ht == 0 && he == 0 && end == 0);
    assert(!hg_bw_diag_peer(target));
    hg_bw_debug = true;
    hg_bw_diag_assoc(f, 52, false);
    assert(raw == 1 && ht == 1 && he == 1 && end == 1);
    assert(ht40 == 1 && intolerant == 1 && he40 == 1);
    reset(); f[30] = 0; f[31] = 0; f[41] = 0;
    hg_bw_diag_assoc(f, 52, false);
    assert(ht40 == 0 && intolerant == 0 && he40 == 0);
    reset(); allowed = 0; hg_bw_diag_assoc(f, 52, false);
    assert(raw == 0); allowed = 1;
    f[10] ^= 1; hg_bw_diag_assoc(f, 52, false); assert(raw == 0); f[10] ^= 1;
    for (unsigned n = 0; n < 28; n++) hg_bw_diag_assoc(f, n, false);
    assert(raw == 0);
    reset(); hg_bw_diag_assoc(f, 51, false); assert(malformed == 1 && he == 0);
    reset(); f[33] = 17; hg_bw_diag_assoc(f, 51, false); assert(he == 0);
    f[33] = 18; f[34] = 36; reset(); hg_bw_diag_assoc(f, 52, false); assert(he == 0);
    f[34] = 35;
    memmove(f + 34, f + 28, 24); memset(f + 28, 0, 6);
    reset(); hg_bw_diag_assoc(f, 58, true); assert(ht == 1 && he == 1 && end == 1);
    /* Every truncation length, including an incomplete IE header. */
    for (unsigned n = 0; n <= 58; n++) {
        unsigned char *short_frame = __builtin_malloc(n ? n : 1);
        memcpy(short_frame, f, n);
        hg_bw_diag_assoc(short_frame, n, true);
        __builtin_free(short_frame);
    }
    puts("PASS: target filtering, rate gate, HT/HE bits, reassociation and truncated IEs");
}
''')
    binary = root / 'test'
    subprocess.run(['cc', '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=address,undefined', '-I', str(root), str(source),
                    '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
    he_source = (root / 'mt_wifi/embedded/mgmt/mgmt_he.c').read_text()
    assoc = (root / 'mt_wifi/embedded/fsm/ap_mgmt_assoc.c').read_text()
    assert assoc.index('hg_bw_diag_assoc((const') < assoc.index('if (!PeerAssocReqCmmSanity(')
    for stage in ('ap-he-build', 'peer-he-parsed', 'he-before-clamp', 'he-final'):
        assert 'stage=' + stage in he_source
    assert 'stage=peer-ht-parsed' in (root / 'mt_wifi/embedded/mgmt/mgmt_ht.c').read_text()
    assert 'bool hg_bw_debug;' in he_source
    assert 'static bool hg_bw_beacon_debug;' in he_source
    assert 'READ_ONCE(hg_mlme_debug) && __ratelimit' in (root / 'mt_wifi/embedded/common/mlme.c').read_text()
print('PASS: complete trial patch chain applies with fuzz=0; instrumentation sites present')
