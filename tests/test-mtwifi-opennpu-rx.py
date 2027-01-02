#!/usr/bin/env python3
"""Execute the RV32 scatter reservation helper against bounded host rings."""
from pathlib import Path
import os
import subprocess
import tempfile

root=Path(__file__).resolve().parents[1]
source=root/'local_packages/mtkwifi/mtwifi-an7581/experimental/opennpu/files/hg_rx.c'
stub=r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
#define HG_MT7916_TRANSPORT 1
#define NPU_ADDR_MASK 0x40000000U
#define HG_FW_FENCE() do {fences++;}while(0)
#define HOSTADPT_RX_BASE_PTR(b) (0x1ec0d180U+16U*(b))
#define HOSTADPT_RX_MAX_CNT(b) (HOSTADPT_RX_BASE_PTR(b)+4)
#define HOSTADPT_RX_DMA_IDX(b) (HOSTADPT_RX_BASE_PTR(b)+8)
static u32 regs[2][4],ring[2][512][6];static unsigned fences,reads;
static u32 get(u32 address) {
 reads++;
 if(address>=0x1ec0d180U&&address<0x1ec0d1a0U) return regs[(address-0x1ec0d180U)/16][((address-0x1ec0d180U)%16)/4];
 unsigned band=address>=0x41010000U;
 u32 base=band?0x41010000U:0x41000000U;
 assert(address>=base&&address<base+sizeof(ring[band])&&!((address-base)%24));
 return ring[band][(address-base)/24][0];
}
#define REG32(p) get(p)
'''
harness=r'''
int main(void) {
 regs[0][0]=0x81000000;regs[1][0]=0x81010000;regs[0][1]=regs[1][1]=512;
 assert(hg_host_rx_room(2,1)==-1&&!reads);
 assert(hg_host_rx_room(0,0)==-1&&!reads);
 assert(hg_host_rx_room(0,8)==-1&&!reads);
 assert(hg_host_rx_room(0,7)==1&&fences==2);
 for(unsigned band=0;band<2;band++) {
  for(unsigned head=0;head<512;head++) {
   regs[band][2]=head;
   for(unsigned count=1;count<=7;count++) {
    assert(hg_host_rx_room(band,count)==1);
    for(unsigned offset=0;offset<count+2;offset++) {
     unsigned slot=(head+offset)%512;ring[band][slot][0]=1;
     assert(!hg_host_rx_room(band,count));ring[band][slot][0]=0;
    }
   }
  }
 }
 regs[0][2]=512;assert(hg_host_rx_room(0,1)==-1);regs[0][2]=0;
 regs[0][1]=511;assert(hg_host_rx_room(0,1)==-1);regs[0][1]=512;
 for(unsigned i=0;i<4;i++) {
  regs[0][0]=(u32[]){0x7fffffffU,0xc0000000U,0xbffff000U,0x81000001U}[i];
  assert(hg_host_rx_room(0,1)==-1);
 }
 puts("PASS: actual RV32 scatter-frame reservation; both bands, every wrap position, complete-frame capacity plus guard slots, occupied-slot rejection and malformed-register bounds");
}
'''
with tempfile.TemporaryDirectory(prefix='hg-fw-rx-') as directory:
    path=Path(directory)
    code='\n'.join(line for line in source.read_text().splitlines() if not line.startswith('#include'))
    (path/'test.c').write_text(stub+code+harness)
    subprocess.run([os.environ.get('CC','cc'),'-std=gnu11','-Wall','-Wextra','-Werror',
                    '-fsanitize=address,undefined','-fno-omit-frame-pointer',str(path/'test.c'),'-o',str(path/'test')],check=True)
    subprocess.run([str(path/'test')],check=True,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
