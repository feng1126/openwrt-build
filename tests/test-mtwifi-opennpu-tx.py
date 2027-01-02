"""Run the actual HG RV32 TX worker with bounded DRAM/PCI/host-register models."""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
experimental = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental'
stub = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
#define HG_MT7916_TRANSPORT 1
#define HG_FW_FENCE() __asm__ volatile("" ::: "memory")
#define NPU_ADDR_MASK 0x40000000U
#define NPU_MBOX_SUCCESS 1
#define NPU_MBOX_EINVAL 2
#define NPU_MBOX_ENODEV 4
static u32 dram[2*1024*1024/4],pci[1024],host[128];
static void *mapped(uintptr_t p,unsigned bytes) {
 if(p>=0x40000000U&&p<0x40200000U) {
  assert(bytes<=0x40200000U-p);return (char*)dram+p-0x40000000U;
 }
 if(p>=0x20000000U&&p<0x20001000U) {
  assert(bytes<=0x20001000U-p);return (char*)pci+p-0x20000000U;
 }
 if(p>=0x1ec0d000U&&p<0x1ec0d200U) {
  assert(bytes<=0x1ec0d200U-p);return (char*)host+p-0x1ec0d000U;
 }
 assert(p>UINT32_MAX);return (void*)p; /* Native test stack/global pointers. */
}
static u32 *reg32(u32 p) {assert(!(p&3));return mapped(p,4);}
#define REG32(p) (*reg32(p))
static void *npu_memcpy(void *d,const void *s,u32 n) {
 return memcpy(mapped((uintptr_t)d,n),mapped((uintptr_t)s,n),n);
}
static void *npu_memset(void *d,int c,u32 n) {return memset(mapped((uintptr_t)d,n),c,n);}
'''
harness = r'''
static struct hg_npu_fw_tx_config config(unsigned layout) {
 return (struct hg_npu_fw_tx_config){HG_FW_MAGIC,HG_FW_ABI,1,
  0x20000000U,0x80050000U,0x80060000U,8,256,128,72,layout,3072,1024};
}
static int configure(struct hg_npu_fw_tx_config c,unsigned band) {
 u32 msg[15]={band};memcpy(msg+2,&c,sizeof(c));
 return hg_wifi_tx_configure(msg,sizeof(msg),1,0);
}
static void setup(void) {
 memset(dram,0,sizeof(dram));memset(pci,0,sizeof(pci));memset(host,0,sizeof(host));
 hg_wifi_tx_reset();
 REG32(HG_HOST_IN(0))=0x80010000U;REG32(HG_HOST_IN(0)+4)=1024;
 pci[0]=0x80050000U;pci[1]=8;
}
static void packet(unsigned index,unsigned token,unsigned length) {
 unsigned a=0x40010000U+208*index;
 REG32(a+4)=0x80070000U;
 REG32(a+8)=REG32(a+12)=~0U; /* Opaque reserved values must never be followed. */
 for(unsigned i=0;i<76;i+=4)REG32(a+16+i)=0x11223344U;
 REG32(a+48)=0x80U|(token<<16);
 memset(mapped(0x40070000U,length),0xa5,length);
 REG32(a)=1U|(76U<<1)|(length<<18);
}
int main(void) {
 for(unsigned layout=0;layout<=1;layout++) {
  setup();struct hg_npu_fw_tx_config c=config(layout);
  assert(configure(c,1)==NPU_MBOX_EINVAL&&!hg_tx[1].configured);
  c.descriptors=0xffffff00U;assert(configure(c,0)==NPU_MBOX_EINVAL);
  c=config(layout);c.parse_offset=250;assert(configure(c,0)==(layout?NPU_MBOX_EINVAL:NPU_MBOX_SUCCESS));
  setup();c=config(layout);assert(configure(c,0)==NPU_MBOX_SUCCESS);
  assert(configure(c,0)==NPU_MBOX_EINVAL&&!hg_wifi_tx_ready());
  packet(0,3072,64);REG32(HG_HOST_IN(0)+8)=1;hg_wifi_tx_poll(0);
  assert(hg_tx[0].submitted==1&&hg_tx[0].input_head==1&&pci[2]==1);
  assert(REG32(HG_HOST_IN(0)+12)==1);
  assert(REG32(0x40060000U+32)==(0x80U|(3072U<<16)));
  assert(REG32(0x40060000U+36)==0x01223344U);
  assert(REG32(0x40060000U+40)==0x80070000U&&REG32(0x40060000U+64)==64);
  for(unsigned i=1;i<6;i++)assert(!REG32(0x40060000U+40+4*i));
  assert(REG32(0x40050000U)==0x80060000U&&!REG32(0x4005000cU));
  if(layout) {
   assert(REG32(0x40050004U)==((256U<<16)|0x40000000U));
   assert(!REG32(0x40050008U));
   for(unsigned i=0;i<64;i++)assert(((unsigned char*)mapped(0x40060080U,72))[i]==0xa5);
   for(unsigned i=64;i<72;i++)assert(!((unsigned char*)mapped(0x40060080U,72))[i]);
  } else {
   assert(REG32(0x40050004U)==((76U<<16)|0x4000U|64U));
   assert(REG32(0x40050008U)==0x80070000U);
  }
  /* No producer advance means no duplicate transmission, even with DONE=1. */
  hg_wifi_tx_poll(0);assert(hg_tx[0].submitted==1);
  for(unsigned i=1;i<=3;i++)packet(i,3072+i,64);
  REG32(HG_HOST_IN(0)+8)=4;hg_wifi_tx_poll(0);
  assert(hg_tx[0].submitted==3&&hg_tx[0].full&&hg_tx[0].input_head==3);
  pci[3]=2;hg_wifi_tx_poll(0);assert(hg_tx[0].submitted==4);
  /* Corrupt tokens stop without acknowledging/releasing their host payload. */
  packet(4,2,64);REG32(HG_HOST_IN(0)+8)=5;hg_wifi_tx_poll(0);
  assert(hg_tx[0].fault==2&&hg_tx[0].input_head==4);
  hg_wifi_tx_poll(0);assert(hg_tx[0].submitted==4);
 }
 setup();assert(configure(config(0),0)==NPU_MBOX_SUCCESS);
 hg_tx[0].input_head=1023;packet(1023,3072,64);packet(0,3073,64);
 REG32(HG_HOST_IN(0)+8)=1;hg_wifi_tx_poll(0);
 assert(hg_tx[0].submitted==2&&hg_tx[0].input_head==1);
 setup();assert(configure(config(0),0)==NPU_MBOX_SUCCESS);
 packet(0,3072,64);REG32(HG_HOST_IN(0)+8)=1024;hg_wifi_tx_poll(0);
 assert(hg_tx[0].fault==1&&!hg_tx[0].submitted);
 puts("PASS: actual RV32 host-TX worker; config bounds, both vendor descriptor layouts, token preservation, TXP rebasing, parse padding, producer/consumer ordering, guard space, wrap and malformed-request retention");
}
'''
with tempfile.TemporaryDirectory(prefix='hg-fw-tx-') as directory:
    tmp = Path(directory)
    for directory, name in [(experimental / 'airoha-rx', 'hg_npu_fw_abi.h'),
                            (experimental / 'opennpu/files', 'hg_gate.h')]:
        (tmp / name).write_text((directory / name).read_text())
    implementation = '\n'.join(line for line in (experimental / 'opennpu/files/hg_tx.c').read_text().splitlines()
                               if not line.startswith('#include '))
    (tmp / 'test.c').write_text(stub + '\n#include "hg_gate.h"\n' + implementation + harness)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-Wno-int-to-pointer-cast', '-fsanitize=address,undefined',
                    '-fno-omit-frame-pointer', str(tmp / 'test.c'), '-o', str(tmp / 'test')], check=True)
    subprocess.run([str(tmp / 'test')], check=True,
                   env={**os.environ, 'UBSAN_OPTIONS': 'halt_on_error=1'})
