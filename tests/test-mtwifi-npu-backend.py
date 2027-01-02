"""Execute the real RX/TX/NAPI backend with fake Linux primitives and MMIO.

ASan/UBSan check software ownership, scheduling and register roles. No physical
IRQ, kernel concurrency, firmware handshake, DMA stop or throughput is proved.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--sdk-directory', type=Path)
parser.add_argument('--kernel-tree', type=Path)
args = parser.parse_args()
if bool(args.sdk_directory) != bool(args.kernel_tree):
    parser.error('--sdk-directory and --kernel-tree must be provided together')

stub = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
typedef uint8_t u8;
typedef uint32_t u32,__le32;
typedef uint64_t u64,__le64,dma_addr_t;
typedef int spinlock_t,irqreturn_t;
struct device {int refs,kind;};
struct pci_dev {struct device dev;unsigned vendor,device;};
#define dev_is_pci(d) ((d)->kind==1)
#define to_pci_dev(d) container_of(d,struct pci_dev,dev)
#define IS_REACHABLE(config) 1
struct sk_buff {unsigned char *head,*data,*frag;unsigned len,capacity,linear,id;};
#define __packed __attribute__((packed))
#define static_assert _Static_assert
#define GFP_KERNEL 0
#define GFP_ATOMIC 1
#define THIS_MODULE NULL
#define MODULE_LICENSE(x)
#define MODULE_DESCRIPTION(x)
#define EXPORT_SYMBOL_GPL(x)
#define cpu_to_le32(x) ((u32)(x))
#define le32_to_cpu(x) ((u32)(x))
#define upper_32_bits(x) ((u32)((u64)(x)>>32))
#define lower_32_bits(x) ((u32)(x))
#define ERR_PTR(x) ((void *)(intptr_t)(x))
#define IS_ERR(x) ((uintptr_t)(x)>(uintptr_t)-4096)
#define IS_ERR_OR_NULL(x) (!(x)||IS_ERR(x))
#define PTR_ERR(x) ((intptr_t)(x))
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,y) ((x)=(y))
#define dma_wmb() do {} while(0)
#define dma_rmb() do {} while(0)
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define IRQ_NONE 0
#define IRQ_HANDLED 1
#define IRQF_SHARED 1
static int allocations,fail_after=-1,module_refs,module_calls,fail_module_at=-1;
static int irq_depth,irq_count,fail_irq,sync_irqs,sync_net;
static unsigned skb_ids,freed[2000];
static dma_addr_t next_dma=0x100000;
static void *zalloc(size_t n) {
 if(fail_after==0)return NULL;if(fail_after>0)fail_after--;
 void *p=calloc(1,n);if(p)allocations++;return p;
}
static void dealloc(void *p) {if(p){allocations--;free(p);}}
#define kzalloc(n,f) zalloc(n)
#define kcalloc(n,s,f) zalloc((n)*(s))
#define kfree(p) dealloc(p)
static struct device *get_device(struct device *d) {d->refs++;return d;}
static void put_device(struct device *d) {d->refs--;}
static void *dma_alloc_coherent(struct device *d,size_t n,dma_addr_t *a,int f) {
 (void)d;(void)f;void *p=zalloc(n);
 if(p){*a=next_dma;next_dma+=((n+4095)/4096)*4096;assert(*a+n<UINT32_MAX);}
 return p;
}
static void dma_free_coherent(struct device *d,size_t n,void *p,dma_addr_t a) {
 (void)d;(void)n;(void)a;dealloc(p);
}
static struct sk_buff *alloc_skb(unsigned n,int flags) {
 (void)flags;struct sk_buff *s=zalloc(sizeof(*s));if(!s)return NULL;
 s->head=zalloc(n+1);if(!s->head){dealloc(s);return NULL;}
 s->data=s->head;s->capacity=n;s->id=++skb_ids;
 assert(s->id<sizeof(freed)/sizeof(freed[0]));return s;
}
static struct sk_buff *packet(unsigned n) {
 struct sk_buff *s=alloc_skb(n,GFP_KERNEL);assert(s);
 s->len=n;s->linear=n;memset(s->data,0xa5,n);return s;
}
static void release(struct sk_buff *s) {
 assert(s&&!freed[s->id]);freed[s->id]++;dealloc(s->head);dealloc(s->frag);dealloc(s);
}
static void dev_consume_skb_any(struct sk_buff *s) {release(s);}
static void dev_kfree_skb_any(struct sk_buff *s) {release(s);}
static void skb_put_data(struct sk_buff *s,const void *p,unsigned n) {
 assert(s->len+n<=s->capacity);memcpy(s->data+s->len,p,n);s->len+=n;
}
static int skb_copy_bits(const struct sk_buff *s,int offset,void *dest,int len) {
 assert(!offset&&len==(int)s->len);memcpy(dest,s->data,len);return 0;
}
static void spin_lock_init(spinlock_t *l) {*l=0;}
static void spin_lock_bh(spinlock_t *l) {assert(!*l);*l=1;}
static void spin_unlock_bh(spinlock_t *l) {assert(*l);*l=0;}
#define spin_lock_irqsave(l,f) do {(f)=irq_depth++;spin_lock_bh(l);} while(0)
#define spin_unlock_irqrestore(l,f) do {spin_unlock_bh(l);assert(--irq_depth==(int)(f));} while(0)
static bool try_module_get(void *m) {
 (void)m;if(module_calls++==fail_module_at)return false;module_refs++;return true;
}
static void module_put(void *m) {(void)m;assert(module_refs>0);module_refs--;}
struct work_struct {void (*fn)(struct work_struct *);};
struct delayed_work {struct work_struct work;bool queued;};
#define INIT_DELAYED_WORK(w,f) do {(w)->work.fn=(f);(w)->queued=false;} while(0)
#define to_delayed_work(w) container_of(w,struct delayed_work,work)
#define system_wq NULL
#define msecs_to_jiffies(n) (n)
static bool queue_delayed_work(void *q,struct delayed_work *w,unsigned delay) {
 (void)q;assert(delay==1);if(w->queued)return false;w->queued=true;return true;
}
static void cancel_delayed_work_sync(struct delayed_work *w) {w->queued=false;}
struct net_device {int present;};
struct napi_struct {
 struct net_device *dev;int (*poll)(struct napi_struct *,int);
 bool enabled,scheduled,added;unsigned completes;
};
static struct net_device *alloc_netdev_dummy(int n) {assert(!n);return zalloc(sizeof(struct net_device));}
static void free_netdev(struct net_device *d) {dealloc(d);}
static void netif_napi_add(struct net_device *d,struct napi_struct *n,int (*poll)(struct napi_struct *,int)) {
 n->dev=d;n->poll=poll;n->added=true;
}
static void netif_napi_del(struct napi_struct *n) {assert(!n->enabled&&!n->scheduled);n->added=false;}
static void napi_enable(struct napi_struct *n) {assert(n->added&&!n->enabled);n->enabled=true;}
static void napi_schedule(struct napi_struct *n) {assert(n->enabled);n->scheduled=true;}
static bool napi_complete_done(struct napi_struct *n,int work) {
 (void)work;assert(n->enabled&&n->scheduled);n->scheduled=false;n->completes++;return true;
}
static void napi_disable(struct napi_struct *n) {
 assert(n->enabled);
 if(n->scheduled){assert(!n->poll(n,64));assert(!n->scheduled);}
 n->enabled=false;
}
static int request_irq(int irq,irqreturn_t (*handler)(int,void *),int flags,const char *name,void *priv) {
 assert(irq>=0&&handler&&flags==IRQF_SHARED&&name&&priv);
 if(fail_irq)return -EBUSY;irq_count++;return 0;
}
static void free_irq(int irq,void *priv) {assert(irq>=0&&priv&&irq_count>0);irq_count--;}
static void synchronize_irq(int irq) {assert(irq>=0);sync_irqs++;}
static void synchronize_net(void) {sync_net++;}
struct regmap {
 u32 regs[128];unsigned calls,writes,last_ack,fail_call;bool fail_next;
 void (*on_unmask)(struct regmap *);
};
static unsigned reg_index(u32 reg) {assert(reg>=0x30d000&&reg<0x30d200&&!(reg&3));return (reg-0x30d000)/4;}
static int reg_access(struct regmap *m) {assert(irq_depth);m->calls++;if(m->fail_next||m->calls==m->fail_call){m->fail_next=false;return -EIO;}return 0;}
static int regmap_read(struct regmap *m,u32 reg,u32 *value) {
 int ret=reg_access(m);if(ret)return ret;*value=m->regs[reg_index(reg)];return 0;
}
static int regmap_write(struct regmap *m,u32 reg,u32 value) {
 int ret=reg_access(m);if(ret)return ret;m->writes++;
 if(reg==0x30d030){m->regs[reg_index(reg)]&=~value;m->last_ack=value;}
 else m->regs[reg_index(reg)]=value;
 return 0;
}
static int regmap_update_bits(struct regmap *m,u32 reg,u32 mask,u32 value) {
 int ret=reg_access(m);if(ret)return ret;m->writes++;
 unsigned index=reg_index(reg);m->regs[index]=(m->regs[index]&~mask)|(value&mask);
 if((value&mask)&&m->on_unmask){void (*fn)(struct regmap *)=m->on_unmask;m->on_unmask=NULL;fn(m);}
 return 0;
}
struct airoha_npu {struct device *dev;struct regmap *regmap;int irqs[6];};
struct airoha_ppe_dev {int refs;};
static struct airoha_npu provider;
static struct airoha_ppe_dev ppe_provider;
static int npu_refs,provider_gets,fail_npu_get,fail_ppe_get;
static struct airoha_npu *airoha_npu_get(struct device *d) {
 assert(d&&dev_is_pci(d));provider_gets++;
 if(fail_npu_get==1)return ERR_PTR(-ENODEV);
 if(fail_npu_get==2)return NULL;
 npu_refs++;get_device(provider.dev);return &provider;
}
static void airoha_npu_put(struct airoha_npu *n) {
 assert(n==&provider&&npu_refs>0);npu_refs--;put_device(n->dev);
}
static struct airoha_ppe_dev *airoha_ppe_get_dev(struct device *d) {
 assert(d);if(fail_ppe_get==1)return ERR_PTR(-ENODEV);
 if(fail_ppe_get==2)return NULL;
 ppe_provider.refs++;return &ppe_provider;
}
static void airoha_ppe_put_dev(struct airoha_ppe_dev *p) {
 assert(p==&ppe_provider&&p->refs>0);p->refs--;
}
'''

harness = r'''
static struct device device;
static struct regmap map;
static unsigned received[2],last_length;
static u8 metadata[HG_NPU_TX_MT7916_META_LEN];
static void receive(void *priv,struct sk_buff *skb,u32 info,u32 data) {
 struct hg_npu_backend *b=*(struct hg_npu_backend **)priv;
 assert(!b->rx->lock);assert((info&0x3ffffff)==0x123&&data==b->band);
 assert(skb->data[0]==0x10+b->band);received[b->band]++;last_length=skb->len;release(skb);
}
static const struct hg_npu_backend_callbacks callbacks={receive};
static int send(struct hg_npu_backend *b,struct sk_buff *skb) {
 metadata[HG_NPU_TX_TOKEN_OFFSET]=skb->id&0xff;
 metadata[HG_NPU_TX_TOKEN_OFFSET+1]=(skb->id>>8)&0xff;
 return hg_npu_backend_submit(b,skb,metadata,sizeof(metadata));
}
static struct hg_npu_backend *make_backend(struct hg_npu_backend **owner,u32 band) {
 struct hg_npu_backend *b=hg_npu_backend_alloc(&device,&map,19+band,band,&callbacks,owner);
 assert(!IS_ERR(b));*owner=b;return b;
}
static int poll_backend(struct hg_npu_backend *b,int budget) {
 assert(b->napi.enabled&&b->napi.scheduled);return b->napi.poll(&b->napi,budget);
}
static void run_work(struct hg_npu_backend *b) {
 assert(b->tx_work.queued);b->tx_work.queued=false;b->tx_work.work.fn(&b->tx_work.work);
}
static void inject(struct hg_npu_backend *b,u32 offset,unsigned total,unsigned length,unsigned part,unsigned parts,bool last) {
 struct hg_npu_rx *rx=b->rx;u32 index=(rx->tail+offset)%rx->count;
 assert(length<=rx->capacity);memset(rx->slots[index].buffer,0x10+b->band,length);
 rx->desc[index].info=0x123|(part<<26)|(parts<<29);
 rx->desc[index].data=b->band;
 rx->desc[index].ctrl=HG_NPU_RX_DONE|(total<<15)|(length<<1)|(last?HG_NPU_RX_LAST:0);
}
static void signal_irq(struct hg_npu_backend *b) {
 map.regs[0x30/4]|=HG_NPU_IRQ_BIT(b->band);
 assert(hg_npu_backend_irq(b->irq,b)==IRQ_HANDLED);
}
static void start(struct hg_npu_backend *b) {
 assert(!hg_npu_backend_arm(b));assert(!hg_npu_backend_run(b));
 assert(!poll_backend(b,64));assert(!b->napi.scheduled);
 assert(map.regs[(0x34+4*b->band)/4]&HG_NPU_IRQ_BIT(b->band));
}
static void stop(struct hg_npu_backend *b) {
 assert(!hg_npu_backend_pause(b));
 assert(hg_npu_backend_free(b)==-EBUSY); /* host pause is NOT DMA stop */
 assert(!hg_npu_backend_mark_quiesced(b));assert(!hg_npu_backend_free(b));
}
static struct hg_npu_backend *race_backend;
static void race_packet(struct regmap *m) {(void)m;inject(race_backend,0,64,64,0,0,false);}
int main(void) {
 struct hg_npu_backend *a,*b;struct hg_npu_backend_state state;
 struct hg_npu_rx_layout rx_layout;struct hg_npu_tx_layout tx_layout;
 memset(metadata,0x6b,sizeof(metadata));
 assert(PTR_ERR(hg_npu_backend_alloc(&device,&map,19,2,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_backend_alloc(&device,NULL,19,0,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_backend_alloc(&device,&map,-1,0,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_backend_alloc(&device,&map,19,0,NULL,NULL))==-EINVAL);
 /* Rollback across both DMA rings and dummy-netdev allocation. */
 int failures[]={0,1,2,3,4,515,516,517,518,519,1542,1543};
 for(unsigned i=0;i<sizeof(failures)/sizeof(failures[0]);i++) {
  fail_after=failures[i];next_dma=0x100000;
  a=hg_npu_backend_alloc(&device,&map,19,0,&callbacks,NULL);
  assert(IS_ERR(a)&&PTR_ERR(a)==-ENOMEM&&!allocations&&!device.refs&&!map.calls);
 }
 fail_after=-1;next_dma=0x100000;
 a=make_backend(&a,0);assert(!map.calls&&!irq_count&&!module_refs);
 hg_npu_backend_get_layout(a,&rx_layout,&tx_layout);
 assert(rx_layout.count==512&&tx_layout.count==1024);
 assert(rx_layout.descriptors==a->rx->desc_dma&&tx_layout.descriptors==a->tx->desc_dma);
 assert(hg_npu_backend_run(a)==-ESHUTDOWN);
 assert(hg_npu_backend_pause(a)==-EINVAL&&hg_npu_backend_mark_quiesced(a)==-EINVAL);
 struct sk_buff *s=packet(64);unsigned id=s->id;
 assert(send(a,s)==-ESHUTDOWN&&!freed[id]);release(s);
 /* Each module pin failure unwinds IRQ and queue ownership before publish. */
 for(int fail=0;fail<3;fail++) {
  module_calls=0;fail_module_at=fail;
  assert(hg_npu_backend_arm(a)==-ENODEV);
  assert(!irq_count&&!module_refs&&!a->rx->live&&!a->tx->live&&!a->napi.enabled);
 }
 fail_module_at=-1;fail_irq=1;assert(hg_npu_backend_arm(a)==-EBUSY);
 assert(!module_refs&&!irq_count);fail_irq=0;
 assert(!hg_npu_backend_free(a)&&!allocations&&!device.refs);
 memset(&map,0,sizeof(map));a=make_backend(&a,0);b=make_backend(&b,1);
 start(a);start(b);assert(irq_count==2&&module_refs==6);
 assert(hg_npu_backend_arm(a)==-EALREADY&&hg_npu_backend_run(a)==-EALREADY);
 assert(hg_npu_backend_free(a)==-EBUSY);
 /* Shared IRQ: don't consume an unrelated bit or acknowledge another band. */
 map.regs[0x30/4]=HG_NPU_IRQ_BIT(1);unsigned writes=map.writes;
 assert(hg_npu_backend_irq(a->irq,a)==IRQ_NONE&&map.writes==writes);
 map.regs[0x30/4]|=HG_NPU_IRQ_BIT(0);inject(a,0,64,64,0,0,false);inject(b,0,64,64,0,0,false);
 assert(hg_npu_backend_irq(a->irq,a)==IRQ_HANDLED);
 assert(map.last_ack==HG_NPU_IRQ_BIT(0)&&map.regs[0x30/4]==HG_NPU_IRQ_BIT(1));
 assert(hg_npu_backend_irq(b->irq,b)==IRQ_HANDLED&&!map.regs[0x30/4]);
 assert(poll_backend(a,64)==1&&poll_backend(b,64)==1);
 assert(received[0]==1&&received[1]==1);
 assert(map.regs[0x18c/4]==1&&map.regs[0x19c/4]==1);
 /* RX budget, mask until drain, and zero budget contract. */
 for(unsigned i=0;i<3;i++)inject(a,i,64,64,0,0,false);
 signal_irq(a);unsigned completes=a->napi.completes;
 assert(!poll_backend(a,0)&&a->napi.completes==completes&&received[0]==1);
 assert(poll_backend(a,2)==2&&a->napi.scheduled);
 assert(!(map.regs[0x34/4]&HG_NPU_IRQ_BIT(0)));
 assert(poll_backend(a,2)==1&&!a->napi.scheduled&&received[0]==4);
 /* Partial scatter must not become a busy NAPI loop after rearm. */
 inject(a,0,5000,3000,1,2,false);signal_irq(a);
 assert(!poll_backend(a,64)&&!a->napi.scheduled&&!hg_npu_rx_ready(a->rx));
 inject(a,1,5000,2000,2,2,true);signal_irq(a);
 assert(poll_backend(a,64)==1&&last_length==5000&&received[0]==5);
 /* Complete data appearing during unmask is found even without a new IRQ. */
 race_backend=a;map.on_unmask=race_packet;signal_irq(a);
 assert(!poll_backend(a,64)&&a->napi.scheduled);
 assert(poll_backend(a,64)==1&&received[0]==6&&!a->napi.scheduled);
 /* TX final burst is reaped via delayed work without any RX or later TX. */
 unsigned tx_tokens[80];
 for(unsigned i=0;i<80;i++){s=packet(100);tx_tokens[i]=s->id;assert(!send(a,s));}
 assert(a->tx_work.queued&&map.regs[0xa8/4]==80&&a->tx->pending==80);
 /* Validated TX-free events are separate from data RX. Keep buffers until
  * BOTH these events and the consumer snapshots have been seen. */
 for(unsigned i=0;i<80;i++)assert(!hg_npu_backend_tx_done(a,tx_tokens[i]));
 map.regs[0xac/4]=80;run_work(a);assert(a->napi.scheduled);
 assert(!poll_backend(a,64)&&a->tx->pending==16&&a->tx_work.queued);
 run_work(a);assert(!poll_backend(a,64)&&!a->tx->pending&&!a->tx_work.queued);
 /* 5G uses its own producer/consumer pair, not radio0's registers. */
 s=packet(100);id=s->id;assert(!send(b,s));
 assert(map.regs[0xb8/4]==1&&map.regs[0xa8/4]==80);
 map.regs[0xbc/4]=1;run_work(b);assert(!poll_backend(b,64)&&!b->tx->pending);
 assert(!freed[id]&&b->tx->outstanding==1);
 assert(!hg_npu_backend_tx_done(b,id)&&freed[id]==1&&!b->tx->outstanding);
 assert(hg_npu_backend_tx_done(b,id)==-ENOENT);
 int sync_before=sync_net;
 stop(a);assert(sync_net==sync_before+1&&module_refs==3);
 stop(b);assert(!module_refs&&!irq_count&&!allocations&&!device.refs&&sync_irqs>=2);
 /* MMIO failure after ownership publication keeps skb and DMA pinned. */
 memset(&map,0,sizeof(map));a=make_backend(&a,0);start(a);
 s=packet(100);id=s->id;map.fail_next=true;
 assert(!send(a,s)&&!freed[id]);
 hg_npu_backend_get_state(a,&state);
 assert(state.io_error==-EIO&&state.tx.submitted==1&&!state.tx.completed);
 assert(a->rx->live&&a->tx->live&&module_refs==3&&hg_npu_backend_free(a)==-EBUSY);
 s=packet(100);unsigned second=s->id;
 assert(send(a,s)==-EIO&&!freed[second]);release(s);
 assert(hg_npu_backend_pause(a)==-EIO&&!freed[id]);
 assert(hg_npu_backend_free(a)==-EBUSY);
 /* Test-only stop assertion; this is NOT a hardware quiescence proof. */
 assert(!hg_npu_backend_mark_quiesced(a)&&freed[id]==1&&module_refs==1);
 hg_npu_backend_get_state(a,&state);assert(state.tx.aborted==1);
 assert(hg_npu_backend_mark_quiesced(a)==-EALREADY&&hg_npu_backend_run(a)==-ESHUTDOWN);
 assert(hg_npu_backend_pause(a)==-EALREADY&&!hg_npu_backend_free(a));
 assert(!allocations&&!device.refs&&!module_refs&&!irq_count);
 /* Impossible consumer index faults the scheduler, never frees outstanding TX. */
 memset(&map,0,sizeof(map));a=make_backend(&a,0);start(a);
 s=packet(64);id=s->id;assert(!send(a,s));
 map.regs[0xac/4]=1024;run_work(a);assert(!poll_backend(a,64));
 assert(a->io_error==-EPROTO&&!freed[id]&&!a->napi.scheduled);
 assert(hg_npu_backend_pause(a)==-EPROTO);
 assert(!hg_npu_backend_mark_quiesced(a)&&!hg_npu_backend_free(a)&&freed[id]);
 /* Read, IRQ acknowledgement, TX consumer read and rearm failures all stop
  * scheduling and retain the live rings until externally confirmed stop. */
 for(unsigned stage=0;stage<4;stage++) {
  memset(&map,0,sizeof(map));a=make_backend(&a,0);start(a);
  map.regs[0x30/4]|=HG_NPU_IRQ_BIT(0);
  if(stage<2) {
   map.fail_call=map.calls+(stage==0?1:3);
   assert(hg_npu_backend_irq(a->irq,a)==(stage==0?IRQ_NONE:IRQ_HANDLED));
  } else {
   assert(hg_npu_backend_irq(a->irq,a)==IRQ_HANDLED);
   map.fail_call=map.calls+(stage==2?1:2);
   assert(!poll_backend(a,64));
  }
  assert(a->io_error==-EIO&&a->rx->live&&a->tx->live&&hg_npu_backend_free(a)==-EBUSY);
  assert(hg_npu_backend_pause(a)==-EIO);
  assert(!hg_npu_backend_mark_quiesced(a)&&!hg_npu_backend_free(a));
 }
 /* Failed arm never publishes any descriptor address to hardware. */
 memset(&map,0,sizeof(map));a=make_backend(&a,0);map.fail_next=true;
 assert(hg_npu_backend_arm(a)==-EIO&&!module_refs&&!irq_count);
 assert(!map.regs[0x180/4]&&!map.regs[0xa0/4]);assert(!hg_npu_backend_free(a));
 assert(!allocations&&!device.refs&&!module_refs&&!irq_count&&!irq_depth);
 /* mt76-style provider acquisition: reject auxiliary HIF; unwind NPU/PPE in
  * every failure path; provider allocation itself never touches MMIO. */
 struct pci_dev primary={.dev={.kind=1},.vendor=0x14c3,.device=0x7906};
 struct pci_dev auxiliary={.dev={.kind=1},.vendor=0x14c3,.device=0x790a};
 provider.dev=&device;provider.regmap=&map;provider.irqs[0]=100;provider.irqs[1]=101;
 unsigned io_calls=map.calls;
 assert(PTR_ERR(hg_npu_backend_attach(NULL,0,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_backend_attach(&device,0,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_backend_attach(&primary.dev,2,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_backend_attach(&auxiliary.dev,0,&callbacks,NULL))==-EOPNOTSUPP);
 assert(!provider_gets);
 fail_npu_get=1;assert(PTR_ERR(hg_npu_backend_attach(&primary.dev,0,&callbacks,NULL))==-ENODEV);
 fail_npu_get=2;assert(PTR_ERR(hg_npu_backend_attach(&primary.dev,0,&callbacks,NULL))==-EOPNOTSUPP);
 fail_npu_get=0;
 for(int mode=1;mode<=2;mode++) {
  fail_ppe_get=mode;
  assert(IS_ERR(hg_npu_backend_attach(&primary.dev,0,&callbacks,NULL)));
  assert(!npu_refs&&!ppe_provider.refs&&!device.refs);
 }
 fail_ppe_get=0;provider.irqs[0]=-1;
 assert(PTR_ERR(hg_npu_backend_attach(&primary.dev,0,&callbacks,NULL))==-ENODEV);
 assert(!npu_refs&&!ppe_provider.refs&&!device.refs);provider.irqs[0]=100;
 fail_after=0;
 assert(PTR_ERR(hg_npu_backend_attach(&primary.dev,0,&callbacks,NULL))==-ENOMEM);
 fail_after=-1;assert(!npu_refs&&!ppe_provider.refs&&!device.refs);
 a=hg_npu_backend_attach(&primary.dev,1,&callbacks,&a);
 assert(!IS_ERR(a)&&a->irq==101&&a->band==1);
 assert(npu_refs==1&&ppe_provider.refs==1&&device.refs==3);
 assert(map.calls==io_calls&&!a->armed&&!module_refs);
 assert(!hg_npu_backend_free(a));
 assert(!npu_refs&&!ppe_provider.refs&&!device.refs&&!allocations);
 for(unsigned i=1;i<=skb_ids;i++)assert(freed[i]==1);
 puts("PASS: real RX/TX backend; provider lifecycle, MMIO roles, shared IRQ isolation, NAPI budgets/rearm, partial chains, TX-only completion, rollback, stop phases and retained ownership on faults");
}
'''

with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    # Evaluate actual package recipes with MAKE=echo: no OpenWrt build or shell
    # filesystem commands run. Check both normal and opt-in build dependency paths.
    package = source.parents[1].joinpath('Makefile').read_text()
    options = package.split('MTWIFI_MAKE_OPTS =', 1)[1].split('\ndefine Build/Prepare', 1)[0]
    compile_recipe = re.search(r'define Build/Compile\n.*?\nendef', package, re.S)[0]
    for selected in [None, 'n', 'y']:
        makefile = tmp / 'package.mk'
        makefile.write_text('MAKE := echo\nPKG_BUILD_DIR := /tmp/hg-package-test\n'
                            'LINUX_DIR := /tmp/hg-linux-test\nKERNEL_MAKE_FLAGS := ARCH=arm64\n'
                            + (f'CONFIG_MTWIFI_AIROHA_NPU_RX_TRANSPORT := {selected}\n' if selected else '')
                            + 'MTWIFI_MAKE_OPTS =' + options + '\n' + compile_recipe
                            + '\nall:\n\t$(Build/Compile)\n')
        commands = subprocess.run(['make', '--no-print-directory', '-s', '-f', str(makefile), 'all'],
                                  capture_output=True, text=True, check=True).stdout.splitlines()
        if selected == 'y':
            assert len(commands) == 2 and 'M=/tmp/hg-package-test/hg_airoha_rx ' in commands[0]
            assert 'M=/tmp/hg-package-test/mt_wifi_ap ' in commands[1]
            assert 'KBUILD_EXTRA_SYMBOLS=/tmp/hg-package-test/hg_airoha_rx/Module.symvers' in commands[1]
        else:
            assert len(commands) == 1 and 'M=/tmp/hg-package-test/mt_wifi_ap ' in commands[0]
            assert 'KBUILD_EXTRA_SYMBOLS' not in commands[0]
    print('PASS: actual package recipes build helper before vendor, with optional symbol dependency only')
    for path in source.glob('*.h'):
        tmp.joinpath(path.name).write_text('\n'.join(
            line for line in path.read_text().splitlines() if not line.startswith('#include <linux/')))
    implementations = []
    for name in ['hg_npu_rx.c', 'hg_npu_tx.c', 'hg_npu_backend.c']:
        implementations.append('\n'.join(line for line in source.joinpath(name).read_text().splitlines()
                                         if not line.startswith('#include <linux/')))
    tmp.joinpath('test.c').write_text(stub + '\n'.join(implementations) + harness)
    binary = tmp / 'test'
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-Wno-misleading-indentation', '-fsanitize=address,undefined',
                    '-fno-omit-frame-pointer', '-g', str(tmp / 'test.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
    if args.sdk_directory:
        sdk = args.sdk_directory / 'hostadpt.h'
        references = json.loads((source / 'references.json').read_text())
        expected = next(item['sha256'] for item in references
                        if item['path'].endswith('/hostadpt.h'))
        assert hashlib.sha256(sdk.read_bytes()).hexdigest() == expected, 'SDK hash mismatch'
        kernel_driver = args.kernel_tree / 'drivers/net/ethernet/airoha/airoha_npu.c'

        def definitions(text, names):
            found = {}
            for line in text.splitlines():
                match = re.match(r'#define\s+(\w+)', line)
                if match and match[1] in names:
                    found[match[1]] = line
            assert set(found) == set(names), 'Missing register definitions'
            return '\n'.join(found.values())

        sdk_names = ['HOSTADPT_RX0_BASE_PTR', 'HOSTADPT_RX1_BASE_PTR',
                     'HOSTADPT_RX0_CPU_IDX', 'HOSTADPT_RX1_CPU_IDX',
                     'HOSTADPT_TX2_BASE_PTR', 'HOSTADPT_TX3_BASE_PTR',
                     'HOSTADPT_TX2_DMA_IDX', 'HOSTADPT_TX3_DMA_IDX',
                     'HOSTADPT_TX2_CPU_IDX', 'HOSTADPT_TX3_CPU_IDX',
                     'HOSTADPT_TXRXDONE0_INT_MASK', 'HOSTADPT_TXRXDONE1_INT_MASK']
        kernel_names = ['NPU_WLAN_BASE_ADDR', 'REG_TX_BASE', 'REG_TX_CPU_IDX',
                        'REG_TX_DMA_IDX', 'REG_RX_BASE', 'REG_RX_DMA_IDX',
                        'REG_IRQ_RXDONE', 'NPU_IRQ_RX_MASK']
        our_names = ['HG_NPU_WLAN_BASE', 'HG_NPU_RX_REG', 'HG_NPU_TX_REG',
                     'HG_NPU_IRQ_MASK', 'HG_NPU_IRQ_BIT',
                     'HG_NPU_PRODUCER', 'HG_NPU_CONSUMER']
        comparison = r'''
#include <assert.h>
#define BIT(n) (1U<<(n))
'''
        comparison += definitions(sdk.read_text(encoding='utf-8-sig'), sdk_names) + '\n'
        comparison += definitions(kernel_driver.read_text(), kernel_names) + '\n'
        comparison += definitions((source / 'hg_npu_backend.c').read_text(), our_names) + '\n'
        comparison += r'''
int main(void) {
 unsigned rx_base[]={HOSTADPT_RX0_BASE_PTR,HOSTADPT_RX1_BASE_PTR};
 unsigned rx_cons[]={HOSTADPT_RX0_CPU_IDX,HOSTADPT_RX1_CPU_IDX};
 unsigned tx_base[]={HOSTADPT_TX2_BASE_PTR,HOSTADPT_TX3_BASE_PTR};
 unsigned tx_prod[]={HOSTADPT_TX2_DMA_IDX,HOSTADPT_TX3_DMA_IDX};
 unsigned tx_cons[]={HOSTADPT_TX2_CPU_IDX,HOSTADPT_TX3_CPU_IDX};
 unsigned masks[]={HOSTADPT_TXRXDONE0_INT_MASK,HOSTADPT_TXRXDONE1_INT_MASK};
 assert(HG_NPU_WLAN_BASE==NPU_WLAN_BASE_ADDR);
 for(unsigned band=0;band<2;band++) {
  assert(HG_NPU_RX_REG(band)==HG_NPU_WLAN_BASE+rx_base[band]);
  assert(HG_NPU_RX_REG(band)==REG_RX_BASE(band));
  assert(HG_NPU_RX_REG(band)+HG_NPU_CONSUMER==HG_NPU_WLAN_BASE+rx_cons[band]);
  assert(HG_NPU_RX_REG(band)+HG_NPU_CONSUMER==REG_RX_DMA_IDX(band));
  assert(HG_NPU_TX_REG(band)==HG_NPU_WLAN_BASE+tx_base[band]);
  assert(HG_NPU_TX_REG(band)==REG_TX_BASE(band+2));
  assert(HG_NPU_TX_REG(band)+HG_NPU_PRODUCER==HG_NPU_WLAN_BASE+tx_prod[band]);
  assert(HG_NPU_TX_REG(band)+HG_NPU_PRODUCER==REG_TX_CPU_IDX(band+2));
  assert(HG_NPU_TX_REG(band)+HG_NPU_CONSUMER==HG_NPU_WLAN_BASE+tx_cons[band]);
  assert(HG_NPU_TX_REG(band)+HG_NPU_CONSUMER==REG_TX_DMA_IDX(band+2));
  assert(HG_NPU_IRQ_MASK(band)==HG_NPU_WLAN_BASE+masks[band]);
  assert(HG_NPU_IRQ_MASK(band)==REG_IRQ_RXDONE(band));
  assert(HG_NPU_IRQ_BIT(band)==NPU_IRQ_RX_MASK(band));
 }
}
'''
        tmp.joinpath('registers.c').write_text(comparison)
        comparison_binary = tmp / 'registers'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        str(tmp / 'registers.c'), '-o', str(comparison_binary)], check=True)
        subprocess.run([str(comparison_binary)], check=True)
        print('PASS: backend register roles match pinned SDK and the actual Airoha kernel driver')
