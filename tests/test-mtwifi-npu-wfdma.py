"""Exercise actual WFDMA register transactions with fault-injected MMIO."""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx'
stub = r'''
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t dma_addr_t;
#define __iomem
#define EXPORT_SYMBOL_GPL(x)
#define upper_32_bits(x) ((u32)((uint64_t)(x)>>32))
#define lower_32_bits(x) ((u32)(x))
struct airoha_npu {int dummy;};
static u32 mmio[64];
static unsigned reads,writes,waits,fail_write_at,clear_busy_after;
static int query_error;
static u32 reg_read(const void *address) {
 unsigned index=((const char*)address-(const char*)mmio)/4;assert(index<64);reads++;
 if(index==0&&clear_busy_after&&++waits==clear_busy_after)mmio[0]&=~0xaU;
 return mmio[index];
}
static void reg_write(u32 v,void *address) {
 unsigned index=((char*)address-(char*)mmio)/4;assert(index<64&&index!=7);writes++;
 mmio[index]=writes==fail_write_at?v^1:v;
}
#define readl(p) reg_read(p)
#define writel(v,p) reg_write(v,p)
static void usleep_range(unsigned a,unsigned b) {(void)a;(void)b;}
'''
mock = r'''
static struct hg_npu_fw_status status={HG_FW_MAGIC,HG_FW_ABI,3,1,0,HG_FW_WORKERS,0,3};
int hg_npu_fw_query(struct airoha_npu *npu,struct hg_npu_fw_status *s) {
 assert(npu);*s=status;return query_error;
}
'''
harness = r'''
static struct hg_npu_wfdma new_radio(void) {
 memset(mmio,0,sizeof(mmio));reads=writes=waits=0;
 fail_write_at=clear_busy_after=0;query_error=0;
 status.epoch=1;status.running=0;status.stopped_mask=HG_FW_WORKERS;
 mmio[4]=0x80000000;mmio[5]=1536;mmio[6]=1535;
 return (struct hg_npu_wfdma){.bar=mmio,.bar_size=sizeof(mmio),
  .glo_cfg=0,.irq_mask=4,.rx_ring=16,.rx_irq_bit=1U<<12};
}
int main(void) {
 struct airoha_npu npu;struct hg_npu_fw fw={&npu,1};
 struct hg_npu_wfdma w=new_radio();
 assert(hg_npu_wfdma_take_rx(NULL,&fw,0x1e980000,1536)==-EINVAL);
 w.rx_ring=sizeof(mmio)-12;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EINVAL&&!reads&&!writes);
 w=new_radio();w.irq_mask=20;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EINVAL&&!reads);
 w=new_radio();query_error=-EOPNOTSUPP;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EOPNOTSUPP&&!reads);
 w=new_radio();status.epoch=2;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-ESTALE&&!reads);
 w=new_radio();status.stopped_mask=6;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EBUSY&&!reads);
 w=new_radio();mmio[0]=5;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EBUSY&&!writes);
 w=new_radio();mmio[1]=w.rx_irq_bit;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EBUSY&&!writes);
 w=new_radio();mmio[7]=1;
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EBUSY&&!writes);
 w=new_radio();assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,512)==-EINVAL&&!reads);
 assert(!hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536));
 assert(w.published&&mmio[4]==0x1e980000&&mmio[5]==1536&&mmio[6]==1535&&!mmio[7]);
 assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e990000,512)==-EALREADY);
 status.running=1;assert(hg_npu_wfdma_restore_rx(&w,&fw)==-EBUSY&&w.published);
 status.running=0;mmio[7]=7;assert(hg_npu_wfdma_restore_rx(&w,&fw)==-EBUSY);
 mmio[7]=0;assert(!hg_npu_wfdma_restore_rx(&w,&fw)&&!w.published);
 assert(mmio[4]==0x80000000&&mmio[5]==1536&&mmio[6]==1535);
 for(unsigned failure=1;failure<=3;failure++) {
  w=new_radio();fail_write_at=failure;
  assert(hg_npu_wfdma_take_rx(&w,&fw,0x1e980000,1536)==-EIO&&w.published);
  fail_write_at=0;assert(!hg_npu_wfdma_restore_rx(&w,&fw)&&!w.published);
 }
 w=new_radio();mmio[0]=0xf;clear_busy_after=4;
 assert(!hg_npu_wfdma_stop(&w)&&!(mmio[0]&0xf));
 w=new_radio();mmio[0]=0xf;
 assert(hg_npu_wfdma_stop(&w)==-ETIMEDOUT&&!(mmio[0]&5)&&(mmio[0]&0xa));
 w=new_radio();mmio[0]=~0U;assert(hg_npu_wfdma_stop(&w)==-EIO&&!writes);
 puts("PASS: actual RX WFDMA takeover/restore, firmware epoch and worker gates, idle/IRQ/index checks, no DMA-index writes, partial publication retention, stop timeout and MMIO faults");
}
'''

with tempfile.TemporaryDirectory(prefix='hg-wfdma-') as directory:
    tmp = Path(directory)
    for name in ['hg_npu_fw_abi.h', 'hg_npu_fw.h', 'hg_npu_wfdma.h']:
        (tmp / name).write_text('\n'.join(line for line in (source / name).read_text().splitlines()
                                         if not line.startswith('#include <linux/')))
    implementation = '\n'.join(line for line in (source / 'hg_npu_wfdma.c').read_text().splitlines()
                               if not line.startswith('#include <linux/'))
    (tmp / 'test.c').write_text(stub + '\n#include "hg_npu_wfdma.h"\n' + mock + implementation + harness)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    str(tmp / 'test.c'), '-o', str(tmp / 'test')], check=True)
    subprocess.run([str(tmp / 'test')], check=True,
                   env={**os.environ, 'UBSAN_OPTIONS': 'halt_on_error=1'})
