#!/usr/bin/env python3
"""Exercise the actual shared PPE eligibility parser with bounded buffers."""
from pathlib import Path
import os,subprocess,tempfile
r=Path(__file__).resolve().parents[1]
h=r/'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx/hg_npu_ppe_packet.h'
s=r'''
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include "hg_npu_ppe_packet.h"
int main(void) {
 unsigned char p[2048]={0};
 p[0]=2;p[6]=4;p[12]=8;p[14]=0x45;p[17]=28;p[23]=17;p[39]=8;
 assert(hg_ppe_packet_supported(p,42,42));
 p[20]=0x40;assert(hg_ppe_packet_supported(p,42,42));
 p[20]=0x20;assert(!hg_ppe_packet_supported(p,42,42));p[20]=0;
 p[0]=3;assert(!hg_ppe_packet_supported(p,42,42));p[0]=2;
 p[12]=0x81;assert(!hg_ppe_packet_supported(p,42,42));p[12]=8;
 p[39]=9;assert(!hg_ppe_packet_supported(p,42,42));p[39]=8;
 p[23]=6;p[17]=40;p[46]=0x50;assert(hg_ppe_packet_supported(p,54,54));
 p[46]=0xf0;assert(!hg_ppe_packet_supported(p,54,54));
 memset(p,0,sizeof(p));p[0]=2;p[6]=4;p[12]=0x86;p[13]=0xdd;p[14]=0x60;
 p[19]=8;p[20]=17;p[59]=8;assert(hg_ppe_packet_supported(p,62,62));
 p[20]=0;assert(!hg_ppe_packet_supported(p,62,62));p[20]=17;
 for(unsigned bytes=0;bytes<2100;bytes++) for(unsigned prefix=0;prefix<=128;prefix++) {
  unsigned char *b=malloc(prefix?prefix:1);
  for(unsigned i=0;i<prefix;i++) b[i]=p[i];
  (void)hg_ppe_packet_supported(b,bytes,prefix);
  free(b);
 }
 unsigned seed=1;
 for(unsigned trial=0;trial<200000;trial++) {
  unsigned bytes=(seed=seed*1664525+1013904223)%2100;
  unsigned prefix=(seed=seed*1664525+1013904223)%129;
  unsigned char *b=malloc(prefix?prefix:1);
  for(unsigned i=0;i<prefix;i++) b[i]=(seed=seed*1664525+1013904223)>>24;
  (void)hg_ppe_packet_supported(b,bytes,prefix);free(b);
 }
 puts("PASS: actual PPE parser IPv4/IPv6 TCP/UDP, fallback cases, every prefix bound and 200000 malformed headers under ASan/UBSan");
}
'''
with tempfile.TemporaryDirectory(prefix='hg-ppe-packet-') as tmp:
 p=Path(tmp);(p/'test.c').write_text(s)
 subprocess.run([os.environ.get('CC','cc'),'-std=gnu11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-omit-frame-pointer','-I',str(h.parent),str(p/'test.c'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
