"""Apply the complete patch chain and execute the real v3 event gate under ASan."""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
package = repo / 'local_packages/mtkwifi/mtwifi-an7581'
archive = Path(sys.argv[1]).resolve()
expected = re.search(r'^PKG_HASH:=(\w+)$', (package / 'Makefile').read_text(), re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected

stub = r'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
typedef uint8_t UINT8;
typedef uint16_t UINT16;
typedef uint32_t UINT32;
typedef int BOOLEAN, RTMP_ADAPTER, PKT_TOKEN_CB;
typedef void VOID;
#define TRUE 1
#define FALSE 0
#define MTWF_DBG(...)
#define RMAC_RX_PKT_TYPE_TXRX_NOTIFY 0
#define TXRX_NOTE_GET_TOKEN_LIST(p) ((UINT8 *)(p)+8)
struct txdone_event {UINT32 txdone_0,txdone_1;};
static unsigned calls, tokens;
static void tx_free_v3_notify_handler(RTMP_ADAPTER *a, PKT_TOKEN_CB *cb,
 UINT8 *data, UINT32 count) {
 (void)a;(void)cb;(void)data;calls++;tokens+=count;
}
'''
harness = r'''
static void put32(UINT8 *p, UINT32 v) {for(unsigned i=0;i<4;i++)p[i]=v>>(8*i);}
static void event(unsigned count, const UINT32 *words, unsigned n, UINT32 valid) {
 unsigned bytes=8+4*n;
 /* Exactly sized allocation: a walk past the declared event is an ASan error. */
 UINT8 *p=malloc(bytes);assert(p);memset(p,0,bytes);
 put32(p,bytes|(count<<16));
 for(unsigned i=0;i<n;i++)put32(p+8+4*i,words[i]);
 unsigned before=calls;
 assert(mtf_v3_txdone_handle(NULL,NULL,p)==valid);
 assert(calls==before+(valid&&count!=0));free(p);
}
int main(void) {
 UINT32 pair[]={1|(2<<15)}, single[]={1|(0x7fffU<<15)};
 UINT32 status[]={0x80000000U,0x40000000U,1|(2<<15)};
 UINT32 empty[]={0x3fffffffU}, partial[]={1|(2<<15),0x80000000U};
 event(2,pair,1,TRUE);event(1,single,1,TRUE);
 event(2,status,3,TRUE);event(0,NULL,0,TRUE);
 event(1,NULL,0,FALSE);event(1,status,2,FALSE);
 event(1,empty,1,FALSE);event(3,partial,2,FALSE);
 event(1,pair,1,FALSE); /* Reject excess tokens before releasing the first. */
 UINT8 header[8]={0};put32(header,7);assert(!mtf_v3_txdone_handle(NULL,NULL,header));
 put32(header,9);assert(!mtf_v3_txdone_handle(NULL,NULL,header));
 /* Every incomplete prefix, including long runs of non-token records. */
 UINT32 long_event[128];
 for(unsigned i=0;i<127;i++)long_event[i]=(i&1)?0x80000000U:0x40000000U;
 long_event[127]=single[0];
 for(unsigned n=0;n<128;n++)event(1,long_event,n,FALSE);
 event(1,long_event,128,TRUE);
 /* Random, exactly bounded payloads cannot make the preflight read past them. */
 UINT32 seed=1;
 for(unsigned n=0;n<64;n++) {
  UINT8 *p=malloc(n?n:1);assert(p);
  for(unsigned k=0;k<200;k++) {
   for(unsigned i=0;i<n;i++){seed=seed*1664525U+1013904223U;p[i]=seed>>24;}
   (void)hg_txfree_v3_valid(p,n,k%8);
  }
  free(p);
 }
 assert(tokens==6);
 puts("PASS: actual v3 TX-free gate; exact allocations, P/H records, sentinel halves, zero/excess/truncated tokens, no partial release and bounded fuzz");
}
'''

with tempfile.TemporaryDirectory(prefix='hg-txfree-') as directory:
    root = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(root)], check=True)
    for patch in sorted((package / 'patches').glob('*.patch')):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=root, check=True, stdout=subprocess.DEVNULL)
    text = (root / 'mt_wifi/mac/mt_fmac.c').read_text()
    start = text.index('static BOOLEAN hg_txfree_v3_valid(')
    end = text.index('static UINT32 mtf_v0_txdone_handle(', start)
    code = text[start:end]
    header = (root / 'mt_wifi/include/mac/mac_mt/fmac/mt_fmac.h').read_text()
    names = {'TXDONE_MT7986_P', 'TXDONE_MT7986_H', 'TXDONE_RX_BYTE_CNT_MASK',
             'TXDONE_RX_BYTE_CNT_SHIFT', 'TXDONE_E2_MSDU_ID_CNT_MASK',
             'TXDONE_MSDU_ID_CNT_SHIFT', 'TXDONE_PKT_TYPE_MASK', 'TXDONE_PKT_TYPE_SHIFT'}
    definitions = {}
    for line in header.splitlines():
        match = re.match(r'#define\s+(\w+)', line)
        if match and match[1] in names:
            definitions[match[1]] = line
    assert definitions.keys() == names
    handler = text[text.index('static VOID tx_free_v3_notify_handler('):
                   text.index('static VOID tx_free_v0_notify_handler(')]
    assert 'if (que && token_tx_get_state(que)' in handler
    assert handler.count('data += 4;') == 3  # P/H records and outer loop only.
    source = root / 'test.c'
    source.write_text(stub + '\n'.join(definitions.values()) + '\n' + code + harness)
    binary = root / 'test'
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra',
                    '-Werror', '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    '-g', str(source), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True,
                   env={**os.environ, 'UBSAN_OPTIONS': 'halt_on_error=1'})
