#!/usr/bin/env python3
"""Run actual coherent PPE channel ownership code with fault-injected DMA."""
from pathlib import Path
import os,subprocess,tempfile
root=Path(__file__).resolve().parents[1]
r=root/'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx'
stub=r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stddef.h>
#include <errno.h>
typedef uint32_t u32;typedef uint8_t u8;typedef uint64_t u64;typedef uint32_t __le32;typedef uint64_t dma_addr_t;
typedef struct {int value;} atomic_t;
typedef struct {int held;} spinlock_t;
struct device {int dummy;};struct sk_buff {u32 len,mark,priority;unsigned char data[64];};
struct work_struct {int dummy;};struct delayed_work {struct work_struct work;};
#define static_assert _Static_assert
#define GFP_KERNEL 0
#define THIS_MODULE NULL
#define ETH_HLEN 14
#define ETH_ALEN 6
#define ERR_PTR(e) ((void *)(intptr_t)(e))
#define IS_ERR(p) ((uintptr_t)(p)>(uintptr_t)-4096)
#define EXPORT_SYMBOL_GPL(f)
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define to_delayed_work(p) container_of(p,struct delayed_work,work)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,v) ((x)=(v))
#define min_t(t,a,b) ((t)(a)<(t)(b)?(t)(a):(t)(b))
#define cpu_to_le32(x) ((u32)(x))
#define le32_to_cpu(x) ((u32)(x))
#define lower_32_bits(x) ((u32)(x))
#define dma_wmb() __sync_synchronize()
#define dma_rmb() __sync_synchronize()
#define INIT_DELAYED_WORK(w,f) ((void)(w),(void)(f))
#define system_wq NULL
static int pins,allocations,freed_skbs,attempts,fail_at;
static dma_addr_t next_dma=0x81000000;
static void atomic_set(atomic_t *a,int v){a->value=v;}
static int atomic_read(atomic_t *a){return a->value;}
static int atomic_cmpxchg(atomic_t *a,int old,int new_value){int v=a->value;if(v==old)a->value=new_value;return v;}
static void spin_lock_init(spinlock_t *l){l->held=0;}
static void spin_lock_bh(spinlock_t *l){assert(!l->held);l->held=1;}
static void spin_unlock_bh(spinlock_t *l){assert(l->held);l->held=0;}
static void *kzalloc(size_t n,int flags){(void)flags;return calloc(1,n);}
#define kfree free
static void *dma_alloc_coherent(struct device *d,size_t n,dma_addr_t *dma,int flags){(void)d;(void)flags;if(++attempts==fail_at)return NULL;void *p=calloc(1,n);if(p){*dma=next_dma;next_dma+=(n+4095)&~4095ULL;allocations++;}return p;}
static void dma_free_coherent(struct device *d,size_t n,void *p,dma_addr_t dma){(void)d;(void)n;assert(dma>=0x80000000&&p);allocations--;free(p);}
static int try_module_get(void *m){(void)m;pins++;return 1;}
static void module_put(void *m){(void)m;assert(pins);pins--;}
static unsigned long msecs_to_jiffies(unsigned n){return n;}
static int queue_delayed_work(void *w,struct delayed_work *d,unsigned long delay){(void)w;(void)d;(void)delay;return 1;}
static void cancel_delayed_work_sync(struct delayed_work *d){(void)d;}
static int skb_copy_bits(struct sk_buff *s,unsigned off,void *p,unsigned n){if(off>s->len||n>s->len-off)return -EINVAL;memcpy(p,s->data+off,n);return 0;}
static void dev_kfree_skb_any(struct sk_buff *s){assert(s);freed_skbs++;free(s);}
static int ether_addr_equal(const u8 *a,const u8 *b){return !memcmp(a,b,6);}
static int is_valid_ether_addr(const u8 *a){return !(a[0]&1)&&memcmp(a,"\0\0\0\0\0\0",6);}
'''
harness=r'''
static struct sk_buff *packet(void){struct sk_buff *s=calloc(1,sizeof(*s));s->len=42;u8 *p=s->data;p[0]=2;p[6]=4;p[12]=8;p[14]=0x45;p[17]=28;p[23]=17;p[39]=8;return s;}
int main(void){
 struct device dev;struct hg_npu_ppe *p;struct hg_npu_ppe_config cfg;
 for(int failure=1;failure<=1030;failure+=17){attempts=0;fail_at=failure;next_dma=0x81000000;p=hg_npu_ppe_alloc(&dev,3);if(!IS_ERR(p))assert(!hg_npu_ppe_free(p));assert(!allocations&&!pins);}
 fail_at=0;next_dma=0x81000000;p=hg_npu_ppe_alloc(&dev,7);assert(!IS_ERR(p));
 hg_npu_ppe_get_config(p,&cfg);assert(cfg.magic==HG_PPE_MAGIC&&cfg.epoch==7&&cfg.control>=0x80000000&&cfg.buffer_count==768);
 assert(!hg_npu_ppe_mark_live(p)&&pins==1&&hg_npu_ppe_free(p)==-EBUSY);
 struct sk_buff *s=packet();assert(hg_npu_ppe_ingress(p,s,0,0,1)==-ESHUTDOWN);free(s);
 hg_npu_ppe_gate_ingress(p,true);
 for(unsigned i=0;i<255;i++){s=packet();assert(!hg_npu_ppe_ingress(p,s,i&1,0,1));}
 s=packet();assert(hg_npu_ppe_ingress(p,s,0,0,1)==-ENOSPC);free(s);
 assert(p->stats.pending==255&&!freed_skbs);
 p->control->ingress_consumer=128;assert(hg_npu_ppe_pending(p)==127&&freed_skbs==128);
 u8 mac[6]={2,0,0,0,0,1},meta[76]={0};
 assert(!hg_npu_ppe_publish_station(p,1,0,0,mac,meta,32)&&hg_npu_ppe_station_ready(p,1,0,0,mac));
 hg_npu_ppe_invalidate_stations(p);assert(!hg_npu_ppe_station_ready(p,1,0,0,mac));
 u32 f=hg_npu_ppe_request_fence(p);assert(f&&!hg_npu_ppe_fence_acked(p,f));p->control->fence_ack=f;assert(hg_npu_ppe_fence_acked(p,f));
 hg_npu_ppe_release_fence(p);u32 f2=hg_npu_ppe_request_fence(p);assert(f2!=f&&!hg_npu_ppe_fence_acked(p,f2));
 assert(!hg_npu_ppe_tx_done(p,2048));assert(hg_npu_ppe_tx_done(p,3072)&&p->completions[0].token==3072&&p->completions[0].epoch==7);
 p->control->ingress_consumer=127;assert(hg_npu_ppe_pending(p)==-EPROTO&&p->stats.pending==127);
 assert(hg_npu_ppe_pause(p)==-EPROTO&&hg_npu_ppe_free(p)==-EBUSY);
 assert(!hg_npu_ppe_mark_quiesced(p)&&freed_skbs==255);assert(!hg_npu_ppe_free(p)&&!allocations&&!pins);
 next_dma=0x81000000;p=hg_npu_ppe_alloc(&dev,8);assert(!IS_ERR(p)&&!hg_npu_ppe_mark_live(p));
 for(unsigned i=0;i<1023;i++)assert(hg_npu_ppe_tx_done(p,3072));assert(!atomic_read(&p->error));
 assert(hg_npu_ppe_tx_done(p,3072)&&atomic_read(&p->error)==-ENOSPC);
 hg_npu_ppe_pause(p);hg_npu_ppe_mark_quiesced(p);assert(!hg_npu_ppe_free(p)&&!allocations&&!pins);
 puts("PASS: actual Linux PPE DMA allocation faults, ingress ownership/backpressure/reclaim, station invalidation, monotonic peer fences, isolated completion ranges, overflow retention and module-pinned teardown");
}
'''
with tempfile.TemporaryDirectory(prefix='hg-ppe-host-') as tmp:
 p=Path(tmp)
 def clean(name):return '\n'.join(l for l in (r/name).read_text().splitlines() if not l.startswith('#include'))+'\n'
 (p/'test.c').write_text(stub+clean('hg_npu_fw_abi.h')+clean('hg_npu_ppe_abi.h')+clean('hg_npu_ppe.h')+clean('hg_npu_ppe_packet.h')+clean('hg_npu_ppe.c')+harness)
 subprocess.run([os.environ.get('CC','cc'),'-std=gnu11','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(p/'test.c'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
