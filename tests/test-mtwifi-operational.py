#!/usr/bin/env python3
"""Apply the full vendor patch chain and exercise operational power/PER logic."""
from pathlib import Path
import hashlib
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'local_packages/mtkwifi/mtwifi-an7581'
archive = Path(sys.argv[1]).resolve()
expected = re.search(r'^PKG_HASH:=(\w+)$', (PKG / 'Makefile').read_text(), re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected


def function(source, name):
    start = re.search(r'(?:static )?(?:INT|ULONG) ' + name + r'\(', source).start()
    at = source.index('{', start)
    depth, end = 1, at + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


with tempfile.TemporaryDirectory(prefix='mtwifi-operational-') as directory:
    tmp = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(tmp)], check=True)
    for patch in sorted((PKG / 'patches').glob('*.patch')):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=tmp, check=True, stdout=subprocess.DEVNULL)
    common = (tmp / 'mt_wifi/embedded/common/cmm_info.c').read_text()
    cfg = (tmp / 'mt_wifi/embedded/ap/ap_cfg.c').read_text()
    mlme = (tmp / 'mt_wifi/embedded/common/mlme.c').read_text()
    mlme = mlme[mlme.index('BOOLEAN MlmeEnqueueForRecv('):]
    assert mlme.index('pr_warn("HG_MLME') < mlme.index('NdisAcquireSpinLock(&(Queue->Lock))')
    assert 'static DEFINE_RATELIMIT_STATE(hg_band_limit, 5 * HZ, 1)' in mlme
    assert 'atomic_inc_return(&hg_band_events)' in mlme
    assert (tmp / 'mt_wifi/embedded/include/mtwifi_hg_abi.h').read_bytes() == (
        ROOT / 'patches/mtwifi-iwinfo/src/mtwifi_hg_abi.h').read_bytes()
    code = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#define IN
#define TRUE 1
#define FALSE 0
#define DBDC_BAND_NUM 2
#define RETURN_STATUS_TRUE 0
/* CONFIG_ATE intentionally absent: these are normal AP operations. */
typedef void *PRTMP_ADAPTER;
typedef int INT;
typedef unsigned long ULONG;
typedef uint64_t UINT64;
typedef unsigned char BOOLEAN;
typedef unsigned char UCHAR;
typedef unsigned char UINT8;
typedef signed char INT8;
static int calls, drop, failure;
static int MtCmdTxPowerPercentCtrl(PRTMP_ADAPTER p,BOOLEAN enabled,UCHAR band)
{ calls++;return failure ? -1 : 0; }
static int MtCmdTxPowerDropCtrl(PRTMP_ADAPTER p,INT8 level,UCHAR band)
{ calls++;drop=level;return failure ? -1 : 0; }
static uint64_t div64_u64(uint64_t a,uint64_t b) {return a/b;}
''' + '\n'.join([function(common, 'TxPowerPercentCtrl'),
                 function(common, 'TxPowerDropCtrl'), function(cfg, 'hg_per_mille')]) + r'''
int main(void) {
 void *adapter=(void*)1;
 assert(TxPowerPercentCtrl(adapter,TRUE,0)&&calls==1);
 assert(TxPowerPercentCtrl(adapter,FALSE,1)&&calls==2);
 assert(!TxPowerPercentCtrl(NULL,TRUE,0)&&calls==2);
 assert(!TxPowerPercentCtrl(adapter,2,0)&&calls==2);
 assert(!TxPowerPercentCtrl(adapter,TRUE,2)&&calls==2);
 failure=1;assert(!TxPowerPercentCtrl(adapter,TRUE,0)&&calls==3);failure=0;
 const unsigned values[]={0,1,9,10,15,16,30,31,60,61,90,91,100};
 const unsigned halves[]={0,24,24,18,18,12,12,6,6,2,2,0,0};
 for(unsigned i=0;i<sizeof(values)/sizeof(*values);i++) {
  assert(TxPowerDropCtrl(adapter,values[i],1));assert(drop==halves[i]);
 }
 int before=calls;
 assert(!TxPowerDropCtrl(adapter,101,0)&&calls==before);
 assert(!TxPowerDropCtrl(NULL,50,0)&&calls==before);
 assert(!TxPowerDropCtrl(adapter,50,2)&&calls==before);
 failure=1;assert(!TxPowerDropCtrl(adapter,50,0));
 assert(hg_per_mille(0,0)==0);
 assert(hg_per_mille(10,0)==1000);
 assert(hg_per_mille(0,10)==0);
 assert(hg_per_mille(4618118,12625964)==267);
 assert(hg_per_mille(UINT32_MAX,UINT32_MAX)==500);
 assert(hg_per_mille(UINT32_MAX,1)==999);
 puts("PASS: normal-mode firmware commands, invalid inputs, power reduction bins, 64-bit PER, unlocked rate-limited MLME logs, shared ABI");
}
'''
    (tmp / 'test.c').write_text(code)
    subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Wno-unused-parameter',
                    '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    str(tmp / 'test.c'), '-o', str(tmp / 'test')], check=True)
    subprocess.run([str(tmp / 'test')], check=True)
