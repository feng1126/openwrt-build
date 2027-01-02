"""Run the real experimental transport with fake coherent DMA under ASan/UBSan.

The fake kernel only supplies allocation, skb, endian and locking primitives.
No mailbox, MMIO, firmware or real forwarding behavior is simulated or claimed.
"""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx'

stub = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
typedef uint32_t u32, __le32;
typedef uint64_t u64, __le64, dma_addr_t;
typedef int spinlock_t;
struct device { int refs; };
struct sk_buff { unsigned char *head, *data; unsigned len, capacity; };
#define __packed __attribute__((packed))
#define static_assert _Static_assert
#define GFP_KERNEL 0
#define GFP_ATOMIC 1
#define NET_IP_ALIGN 2
#define THIS_MODULE NULL
#define MODULE_LICENSE(x)
#define MODULE_DESCRIPTION(x)
#define EXPORT_SYMBOL_GPL(x)
#define cpu_to_le32(x) ((u32)(x))
#define le32_to_cpu(x) ((u32)(x))
#define upper_32_bits(x) ((u32)((u64)(x) >> 32))
#define lower_32_bits(x) ((u32)(x))
#define ERR_PTR(x) ((void *)(intptr_t)(x))
#define IS_ERR(x) ((uintptr_t)(x) > (uintptr_t)-4096)
#define PTR_ERR(x) ((intptr_t)(x))
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,y) ((x)=(y))
#define dma_wmb() do {} while (0)
#define dma_rmb() do {} while (0)
static int allocations, fail_after=-1, high_dma, fail_skb, module_refs, fail_module;
static dma_addr_t next_dma = 0x100000;
static void *zalloc(size_t n) {
 if (fail_after == 0) return NULL;
 if (fail_after > 0) fail_after--;
 void *p=calloc(1,n); if(p) allocations++; return p;
}
static void dealloc(void *p) { if(p) { allocations--; free(p); } }
#define kzalloc(n,f) zalloc(n)
#define kcalloc(n,s,f) zalloc((n)*(s))
#define kfree(p) dealloc(p)
static struct device *get_device(struct device *d) {d->refs++; return d;}
static void put_device(struct device *d) {d->refs--;}
static void *dma_alloc_coherent(struct device *d,size_t n,dma_addr_t *a,int f) {
 (void)d;(void)f; void *p=zalloc(n); if(p) { *a=next_dma;next_dma+=0x10000;
 if(high_dma) *a += 1ULL<<32; } return p;
}
static void dma_free_coherent(struct device *d,size_t n,void *p,dma_addr_t a) {
 (void)d;(void)n;(void)a; dealloc(p);
}
static struct sk_buff *alloc_skb(unsigned n,int flags) {
 assert(flags==GFP_ATOMIC); if(fail_skb) {fail_skb=0;return NULL;}
 struct sk_buff *s=zalloc(sizeof(*s)); if(!s) return NULL;
 s->head=zalloc(n); if(!s->head) {dealloc(s);return NULL;}
 s->data=s->head;s->capacity=n;return s;
}
static void skb_put_data(struct sk_buff *s,const void *p,unsigned n) {
 assert(s->len+n<=s->capacity);memcpy(s->data+s->len,p,n);s->len+=n;
}
static void spin_lock_init(spinlock_t *l) {*l=0;}
static void spin_lock_bh(spinlock_t *l) {assert(!*l);*l=1;}
static void spin_unlock_bh(spinlock_t *l) {assert(*l);*l=0;}
static bool try_module_get(void *m) {(void)m;if(fail_module)return false;module_refs++;return true;}
static void module_put(void *m) {(void)m;assert(module_refs>0);module_refs--;}
'''

harness = r'''
static struct device device;
static unsigned delivered, notifications, last_len;
static u32 last_info,last_data;
static unsigned char last_payload[HG_NPU_RX_MAX_FRAME];
static void receive(void *priv,struct sk_buff *skb,u32 info,u32 data) {
 struct hg_npu_rx *rx=*(struct hg_npu_rx **)priv;
 assert(!rx->lock);delivered++;last_len=skb->len;last_info=info;last_data=data;
 assert(skb->len<=sizeof(last_payload));memcpy(last_payload,skb->data,skb->len);
 dealloc(skb->head);dealloc(skb);
}
static void consumed(void *priv,u32 tail) {
 struct hg_npu_rx *rx=*(struct hg_npu_rx **)priv;
 assert(rx->lock);assert(tail==rx->tail);notifications++;
}
static const struct hg_npu_rx_callbacks callbacks={receive,consumed};
static struct hg_npu_rx *new_ring(struct hg_npu_rx **owner) {
 struct hg_npu_rx *rx=hg_npu_rx_alloc(&device,8,3500,&callbacks,owner);
 assert(!IS_ERR(rx));*owner=rx;return rx;
}
static unsigned control(unsigned total,unsigned len,bool last) {
 return HG_NPU_RX_DONE|(total<<15)|(len<<1)|(last?HG_NPU_RX_LAST:0);
}
static void complete(struct hg_npu_rx *rx,unsigned index,unsigned total,unsigned len,
                     unsigned part,unsigned parts,bool last,unsigned char fill) {
 memset(rx->slots[index].buffer,fill,rx->capacity);
 rx->desc[index].ctrl=control(total,len,last);
 rx->desc[index].info=(parts<<29)|(part<<26)|0x12345;
 rx->desc[index].data=0xabcde;
 /* Never accept a producer-supplied pointer/address as the payload source. */
 rx->desc[index].addr=0xdeadcafe;
 rx->desc[index].reserved=UINT64_MAX;
}
static void finish(struct hg_npu_rx *rx) {
 hg_npu_rx_mark_quiesced(rx);hg_npu_rx_mark_quiesced(rx);
 assert(hg_npu_rx_mark_live(rx)==-EBUSY);
 assert(!hg_npu_rx_ready(rx)&&!hg_npu_rx_poll(rx,8));
 assert(!module_refs);assert(hg_npu_rx_free(rx)==0);
 assert(!allocations && !device.refs);
}
int main(void) {
 struct hg_npu_rx *rx;
 struct hg_npu_rx_stats stats;
 struct hg_npu_rx_layout layout;
 assert(PTR_ERR(hg_npu_rx_alloc(&device,7,3500,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_rx_alloc(NULL,8,3500,&callbacks,NULL))==-EINVAL);
 for(int fail=0;fail<11;fail++) {
  fail_after=fail;rx=hg_npu_rx_alloc(&device,8,3500,&callbacks,NULL);
  assert(IS_ERR(rx) && PTR_ERR(rx)==-ENOMEM);
  assert(!allocations && !device.refs);
 }
 fail_after=-1;high_dma=1;rx=hg_npu_rx_alloc(&device,8,3500,&callbacks,NULL);
 assert(IS_ERR(rx)&&PTR_ERR(rx)==-ERANGE);assert(!allocations&&!device.refs);high_dma=0;
 rx=new_ring(&rx);hg_npu_rx_get_layout(rx,&layout);
 assert(layout.count==8&&layout.capacity==3500&&layout.descriptors==rx->desc_dma);
 assert(hg_npu_rx_poll(rx,8)==0);
 assert(!hg_npu_rx_ready(rx));
 fail_module=1;assert(hg_npu_rx_mark_live(rx)==-ENODEV);fail_module=0;
 assert(!hg_npu_rx_mark_live(rx));assert(hg_npu_rx_mark_live(rx)==-EALREADY);
 assert(hg_npu_rx_free(rx)==-EBUSY&&module_refs==1);
 /* Legacy normal frames are valid without LAST or a fragment count. */
 complete(rx,0,128,128,0,0,false,0xa5);
 assert(hg_npu_rx_ready(rx)&&rx->tail==0&&!notifications);
 assert(hg_npu_rx_poll(rx,1)==1&&delivered==1&&last_len==128);
 assert(last_payload[127]==0xa5&&last_data==0xabcde&&last_info==0x12345);
 assert(rx->desc[0].addr==(u32)rx->slots[0].dma&&!rx->desc[0].reserved);
 assert(!(rx->desc[0].ctrl&HG_NPU_RX_DONE));
 /* A contiguous scatter packet may exceed one buffer's capacity. */
 complete(rx,1,5000,3000,1,2,false,0x11);
 assert(!hg_npu_rx_ready(rx));
 unsigned tail=rx->tail,n=notifications;
 assert(!hg_npu_rx_poll(rx,8)&&rx->tail==tail&&notifications==n);
 complete(rx,2,5000,2000,2,2,true,0x22);
 assert(hg_npu_rx_ready(rx));
 assert(hg_npu_rx_poll(rx,8)==1&&delivered==2&&last_len==5000);
 assert(last_payload[2999]==0x11&&last_payload[3000]==0x22&&last_payload[4999]==0x22);
 /* OOM drops/recycles, rather than handing a DMA buffer to the stack. */
 complete(rx,3,128,128,0,0,false,1);fail_skb=1;
 assert(hg_npu_rx_poll(rx,1)==1&&delivered==2&&rx->tail==4);
 /* Oversized lengths, truncated RMAC and bad fragment order are bounded. */
 complete(rx,4,4000,4000,0,0,true,1);
 assert(hg_npu_rx_poll(rx,1)==1&&delivered==2);
 complete(rx,5,10,10,0,0,false,1);
 assert(hg_npu_rx_poll(rx,1)==1&&delivered==2);
 complete(rx,6,5000,3000,2,2,false,1);
 complete(rx,7,5000,2000,2,2,true,1);
 assert(hg_npu_rx_poll(rx,2)==2&&delivered==2&&rx->tail==0&&!rx->discarding);
 /* Ring wrap and per-poll budget. */
 rx->tail=7;complete(rx,7,5000,3000,1,2,false,0x33);
 complete(rx,0,5000,2000,2,2,true,0x44);
 complete(rx,1,64,64,0,0,false,0x55);
 assert(hg_npu_rx_poll(rx,1)==1&&rx->tail==1&&delivered==3);
 assert(hg_npu_rx_poll(rx,1)==1&&rx->tail==2&&delivered==4);
 hg_npu_rx_get_stats(rx,&stats);
 assert(stats.packets==4&&stats.bytes==128+5000+5000+64);
 assert(stats.allocation_drops==1&&stats.malformed==4);
 /* A stop can leave completed packets and a partial-chain drain state.
  * Reopening must not deliver these as part of a new hardware epoch. */
 complete(rx,rx->tail,64,64,0,0,false,0x77);rx->discarding=true;
 unsigned before_stop=delivered, stopped_tail=rx->tail;
 hg_npu_rx_mark_quiesced(rx);
 assert(hg_npu_rx_mark_live(rx)==-EBUSY&&!module_refs);
 assert(!hg_npu_rx_poll(rx,8)&&delivered==before_stop&&rx->tail==stopped_tail);
 finish(rx);
 /* A quiesce before the first start and a failed module pin don't consume
  * the ring. A genuinely fresh ring remains usable after the old one stops. */
 rx=new_ring(&rx);hg_npu_rx_mark_quiesced(rx);
 assert(!hg_npu_rx_mark_live(rx));
 complete(rx,0,64,64,0,0,false,0x88);
 assert(hg_npu_rx_poll(rx,1)==1&&delivered==before_stop+1);
 finish(rx);
 /* Pure decoder fuzzing: no out-of-range walk, integer wrap, or mutation. */
 uint32_t seed=1;
 for(unsigned iteration=0;iteration<100000;iteration++) {
  unsigned ctrl[8],info[8];struct hg_npu_rx_view v;
  for(unsigned i=0;i<8;i++) {seed=seed*1664525u+1013904223u;ctrl[i]=seed;
   seed=seed*1664525u+1013904223u;info[i]=seed;}
  int r=hg_npu_rx_inspect(ctrl,info,8,3500,&v);
  assert(v.fragments<=8&&v.length<=HG_NPU_RX_MAX_FRAME);
  if(r==-EAGAIN)assert(v.fragments==0&&v.length==0);
  if(r==0)assert(v.fragments&&v.length&&v.length<=0x3fff);
 }
 puts("PASS: DMA rollback, 32-bit addresses, ownership, normal/scatter RX, partial completion, wrap, budget, OOM, malformed chains, metadata and fuzz");
}
'''

with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    # Compile the real implementation, replacing only Linux primitives.
    header = '\n'.join(line for line in (source / 'hg_npu_rx.h').read_text().splitlines()
                       if not line.startswith('#include <linux/'))
    (tmp / 'hg_npu_rx.h').write_text(header)
    (tmp / 'hg_npu_rx_wire.h').write_text((source / 'hg_npu_rx_wire.h').read_text())
    implementation = '\n'.join(line for line in (source / 'hg_npu_rx.c').read_text().splitlines()
                               if not line.startswith('#include <linux/'))
    (tmp / 'test.c').write_text(stub + implementation + harness)
    binary = tmp / 'test'
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-g',
                    str(tmp / 'test.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
