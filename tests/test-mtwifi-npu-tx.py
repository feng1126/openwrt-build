"""Exercise the real MT7916 TX transport with fake DMA under ASan/UBSan.

No mailbox, hardware completion semantics, firmware or PPE is simulated. These
tests establish host memory/ownership behavior, not working hardware offload.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile

root = Path(__file__).resolve().parents[1]
source = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental/airoha-rx'
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--sdk-header', type=Path,
                    help='Also check the pinned original npu_host_adpt.h wire layout')
parser.add_argument('--vendor-archive', type=Path,
                    help='Also check the actual vendor CR4 TXP token offset')
args = parser.parse_args()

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
typedef uint32_t u32, __le32;
typedef uint64_t u64, __le64, dma_addr_t;
typedef int spinlock_t;
struct device { int refs; };
struct sk_buff { unsigned char *head, *frag; unsigned len, linear, id; };
#define static_assert _Static_assert
#define GFP_KERNEL 0
#define THIS_MODULE NULL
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
static unsigned barriers;
#define dma_wmb() do {barriers++;} while (0)
#define dma_rmb() do {barriers++;} while (0)
static int allocations, fail_after=-1, module_refs, fail_module, fail_copy;
static int dma_calls, high_dma_at=-1;
static dma_addr_t next_dma=0x100000;
static unsigned skb_ids, consumed, dropped, frees[20000];
static void *zalloc(size_t n) {
 if(fail_after==0)return NULL;
 if(fail_after>0)fail_after--;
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
 if(p){*a=next_dma;next_dma+=0x10000;if(dma_calls++==high_dma_at)*a+=1ULL<<32;}
 return p;
}
static void dma_free_coherent(struct device *d,size_t n,void *p,dma_addr_t a) {
 (void)d;(void)n;(void)a;dealloc(p);
}
static struct sk_buff *packet(unsigned len,bool fragmented) {
 struct sk_buff *s=zalloc(sizeof(*s));assert(s);
 s->len=len;s->linear=fragmented?len/2:len;s->id=++skb_ids;
 assert(s->id<sizeof(frees)/sizeof(frees[0]));
 s->head=zalloc(s->linear+1);assert(s->head);memset(s->head,0xa5,s->linear);
 if(fragmented){s->frag=zalloc(len-s->linear);assert(s->frag);memset(s->frag,0x5a,len-s->linear);}
 return s;
}
static int skb_copy_bits(const struct sk_buff *s,int offset,void *dest,int len) {
 if(fail_copy)return -EFAULT;
 assert(!offset&&len==(int)s->len);memcpy(dest,s->head,s->linear);
 if(s->len>s->linear)memcpy((unsigned char *)dest+s->linear,s->frag,s->len-s->linear);
 return 0;
}
static void release(struct sk_buff *s) {
 assert(s);assert(!frees[s->id]);frees[s->id]++;
 dealloc(s->head);dealloc(s->frag);dealloc(s);
}
static void dev_consume_skb_any(struct sk_buff *s) {consumed++;release(s);}
static void dev_kfree_skb_any(struct sk_buff *s) {dropped++;release(s);}
static void spin_lock_init(spinlock_t *l) {*l=0;}
static void spin_lock_bh(spinlock_t *l) {assert(!*l);*l=1;}
static void spin_unlock_bh(spinlock_t *l) {assert(*l);*l=0;}
static bool try_module_get(void *m) {(void)m;if(fail_module)return false;module_refs++;return true;}
static void module_put(void *m) {(void)m;assert(module_refs>0);module_refs--;}
'''

harness = r'''
static struct device device;
static unsigned notifications;
static u8 metadata[HG_NPU_TX_MT7916_META_LEN];
static void notify(void *priv,u32 head) {
 struct hg_npu_tx *tx=*(struct hg_npu_tx **)priv;
 unsigned index=(head+tx->count-1)%tx->count;
 struct hg_npu_tx_desc *d=&tx->desc[index];
 assert(tx->lock&&head==tx->head&&tx->pending);
 assert(d->ctrl&HG_NPU_TX_DONE);
 assert(((d->ctrl>>1)&0x1ffff)==sizeof(metadata));
 assert(((d->ctrl>>18)&0x1fff)==tx->slots[index].skb->len);
 assert(!d->reserved&&d->addr==(u32)tx->slots[index].dma);
 assert(!memcmp(d->vendor,metadata,sizeof(metadata)));
 for(unsigned i=sizeof(metadata);i<sizeof(d->vendor);i++)assert(!d->vendor[i]);
 assert(barriers>=2);notifications++;
}
static const struct hg_npu_tx_callbacks callbacks={notify};
static struct hg_npu_tx *new_ring(struct hg_npu_tx **owner,unsigned capacity) {
 struct hg_npu_tx *tx=hg_npu_tx_alloc(&device,8,capacity,&callbacks,owner);
 assert(!IS_ERR(tx));*owner=tx;return tx;
}
static int submit(struct hg_npu_tx *tx,struct sk_buff *skb) {
 if(skb){metadata[HG_NPU_TX_TOKEN_OFFSET]=skb->id&0xff;
  metadata[HG_NPU_TX_TOKEN_OFFSET+1]=(skb->id>>8)&0xff;}
 return hg_npu_tx_submit(tx,skb,metadata,sizeof(metadata));
}
/* Model separate, valid TX-free events before the host-consumer snapshot.
 * Tests below also exercise each half alone and the reverse arrival order. */
static int complete_both(struct hg_npu_tx *tx,u32 consumer,int budget) {
 if(consumer<tx->count&&budget>0&&tx->live) {
  unsigned n=(consumer+tx->count-tx->tail)%tx->count;
  if(n<=tx->pending)for(unsigned i=0;i<n&&i<(unsigned)budget;i++) {
   struct hg_npu_tx_slot *slot=&tx->slots[(tx->tail+i)%tx->count];
   assert(!hg_npu_tx_release_token(tx,slot->token));
  }
 }
 return hg_npu_tx_complete(tx,consumer,budget);
}
static void finish(struct hg_npu_tx *tx) {
 hg_npu_tx_mark_quiesced(tx);hg_npu_tx_mark_quiesced(tx);
 assert(!module_refs);assert(!hg_npu_tx_free(tx));
 assert(!allocations&&!device.refs);
}
int main(void) {
 struct hg_npu_tx *tx;
 struct hg_npu_tx_layout layout;
 struct hg_npu_tx_stats stats;
 memset(metadata,0x6b,sizeof(metadata));
 assert(PTR_ERR(hg_npu_tx_alloc(NULL,8,3500,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_tx_alloc(&device,7,3500,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_tx_alloc(&device,1025,3500,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_tx_alloc(&device,8,8192,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_tx_alloc(&device,8,13,&callbacks,NULL))==-EINVAL);
 assert(PTR_ERR(hg_npu_tx_alloc(&device,8,3500,NULL,NULL))==-EINVAL);
 struct hg_npu_tx_callbacks absent={0};
 assert(PTR_ERR(hg_npu_tx_alloc(&device,8,3500,&absent,NULL))==-EINVAL);
 for(int fail=0;fail<11;fail++) {
  fail_after=fail;tx=hg_npu_tx_alloc(&device,8,3500,&callbacks,NULL);
  assert(IS_ERR(tx)&&PTR_ERR(tx)==-ENOMEM&&!allocations&&!device.refs);
 }
 fail_after=-1;
 for(int dma=0;dma<9;dma++) {
  dma_calls=0;high_dma_at=dma;tx=hg_npu_tx_alloc(&device,8,3500,&callbacks,NULL);
  assert(IS_ERR(tx)&&PTR_ERR(tx)==-ERANGE&&!allocations&&!device.refs);
 }
 high_dma_at=-1;next_dma=UINT32_MAX-1000;
 tx=hg_npu_tx_alloc(&device,8,3500,&callbacks,NULL);
 assert(IS_ERR(tx)&&PTR_ERR(tx)==-ERANGE&&!allocations&&!device.refs);
 next_dma=0x100000;
 tx=new_ring(&tx,3500);hg_npu_tx_get_layout(tx,&layout);
 assert(layout.count==8&&layout.capacity==3500&&layout.descriptors==tx->desc_dma);
 struct sk_buff *s=packet(100,true);unsigned id=s->id;
 assert(submit(tx,s)==-ESHUTDOWN&&!frees[id]&&!notifications);
 assert(complete_both(tx,0,1)==-ESHUTDOWN);
 fail_module=1;assert(hg_npu_tx_mark_live(tx)==-ENODEV);fail_module=0;
 assert(!hg_npu_tx_mark_live(tx));assert(hg_npu_tx_mark_live(tx)==-EALREADY);
 assert(hg_npu_tx_free(tx)==-EBUSY&&module_refs==1);
 assert(hg_npu_tx_submit(tx,s,NULL,sizeof(metadata))==-EINVAL&&!frees[id]);
 assert(hg_npu_tx_submit(tx,s,metadata,sizeof(metadata)-1)==-EINVAL&&!frees[id]);
 assert(hg_npu_tx_submit(tx,s,metadata,193)==-EINVAL&&!frees[id]);
 assert(submit(tx,NULL)==-EINVAL);
 struct sk_buff *short_pkt=packet(13,false),*large_pkt=packet(3501,false);
 assert(submit(tx,short_pkt)==-EINVAL);release(short_pkt);
 assert(submit(tx,large_pkt)==-EINVAL);release(large_pkt);
 fail_copy=1;assert(submit(tx,s)==-EFAULT&&!frees[id]&&!notifications&&!tx->pending);
 fail_copy=0;assert(!submit(tx,s)&&!frees[id]&&notifications==1);
 assert(!memcmp(tx->slots[0].buffer,s->head,50));
 assert(!memcmp((u8 *)tx->slots[0].buffer+50,s->frag,50));
 assert(!submit(tx,packet(200,false)));assert(!submit(tx,packet(300,false)));
 s=packet(400,false);id=s->id;
 assert(submit(tx,s)==-ENOSPC&&!frees[id]&&tx->pending==3);release(s);
 assert(complete_both(tx,8,5)==-EPROTO&&tx->pending==3);
 assert(complete_both(tx,UINT32_MAX,5)==-EPROTO&&tx->pending==3);
 assert(complete_both(tx,4,5)==-EPROTO&&tx->pending==3);
 assert(complete_both(tx,3,0)==-EINVAL&&tx->pending==3);
 assert(!complete_both(tx,0,1));
 /* Reclamation ignores all shared pointer/length fields. */
 memset(&tx->desc[0],0xff,sizeof(tx->desc[0]));
 assert(complete_both(tx,3,1)==1&&tx->tail==1&&tx->pending==2);
 assert(complete_both(tx,3,1)==1&&tx->tail==2&&tx->pending==1);
 assert(complete_both(tx,3,5)==1&&tx->tail==3&&!tx->pending);
 assert(!complete_both(tx,3,5));
 hg_npu_tx_get_stats(tx,&stats);
 assert(stats.submitted==3&&stats.bytes==600&&stats.completed==3);
 assert(stats.released==3&&!stats.outstanding);
 assert(stats.full==1&&stats.invalid_completions==3&&!stats.aborted);
 /* Fill, wrap, partially complete, and reuse slots repeatedly. */
 for(unsigned iteration=0;iteration<200;iteration++) {
  for(unsigned i=0;i<3;i++)assert(!submit(tx,packet(3500,i&1)));
  u32 end=tx->head;
  assert(complete_both(tx,end,2)==2);
  assert(complete_both(tx,end,2)==1);
 }
 /* Deterministic model: accepted packets are exactly completed or aborted. */
 uint32_t seed=1;unsigned accepted=0,reaped=0;
 for(unsigned iteration=0;iteration<10000;iteration++) {
  seed=seed*1664525u+1013904223u;
  if(seed&0x100) {
   s=packet(14+seed%3487,seed&1);id=s->id;
   int ret=submit(tx,s);
   if(ret){assert(ret==-ENOSPC&&!frees[id]);release(s);}else accepted++;
  } else {
   unsigned n=tx->pending?seed%(tx->pending+1):0;
   u32 end=(tx->tail+n)%tx->count;int budget=1+seed%4;
   int ret=complete_both(tx,end,budget);
   assert(ret==(int)(n<(unsigned)budget?n:(unsigned)budget));reaped+=ret;
  }
 }
 unsigned remaining=tx->pending;assert(accepted==reaped+remaining);
 unsigned before=dropped;
 hg_npu_tx_mark_quiesced(tx);hg_npu_tx_get_stats(tx,&stats);
 assert(stats.aborted==remaining&&dropped-before==remaining&&!tx->pending);
 s=packet(100,false);id=s->id;
 assert(submit(tx,s)==-ESHUTDOWN&&!frees[id]);release(s);
 assert(complete_both(tx,0,1)==-ESHUTDOWN);
 assert(hg_npu_tx_mark_live(tx)==-EBUSY);
 finish(tx);
 /* A generic NPU can retain the payload pointer after consuming a descriptor.
  * Host completion alone must not release skb or allow that slot's overwrite. */
 tx=new_ring(&tx,3500);assert(!hg_npu_tx_mark_live(tx));
 unsigned tokens[8],ids[8];
 for(unsigned i=0;i<8;i++) {
  s=packet(100,false);tokens[i]=s->id;ids[i]=s->id;assert(!submit(tx,s));
  assert(hg_npu_tx_complete(tx,tx->head,1)==1&&!frees[ids[i]]);
 }
 assert(!tx->pending&&tx->outstanding==8&&tx->head==0);
 s=packet(100,false);id=s->id;assert(submit(tx,s)==-ENOSPC&&!frees[id]);release(s);
 assert(!hg_npu_tx_release_token(tx,tokens[0])&&frees[ids[0]]==1);
 assert(hg_npu_tx_release_token(tx,tokens[0])==-ENOENT);
 assert(hg_npu_tx_release_token(tx,65536)==-EINVAL);
 s=packet(100,false);id=s->id;assert(!submit(tx,s)&&tx->head==1);
 assert(!hg_npu_tx_release_token(tx,id)&&!frees[id]);
 assert(hg_npu_tx_release_token(tx,id)==-ENOENT&&!frees[id]);
 assert(hg_npu_tx_complete(tx,1,1)==1&&frees[id]==1);
 for(unsigned i=1;i<8;i++)assert(!hg_npu_tx_release_token(tx,tokens[i])&&frees[ids[i]]==1);
 hg_npu_tx_get_stats(tx,&stats);assert(stats.released==9&&!stats.outstanding);
 /* Duplicate live tokens never consume a second skb. */
 s=packet(100,false);id=s->id;assert(!submit(tx,s));
 struct sk_buff *duplicate=packet(100,false);unsigned duplicate_id=duplicate->id;
 assert(hg_npu_tx_submit(tx,duplicate,metadata,sizeof(metadata))==-EEXIST);
 assert(!frees[duplicate_id]);release(duplicate);
 finish(tx);assert(frees[id]==1);
 tx=new_ring(&tx,HG_NPU_TX_MAX_LEN);assert(!hg_npu_tx_mark_live(tx));
 assert(!submit(tx,packet(HG_NPU_TX_MAX_LEN,true)));
 assert((tx->desc[0].ctrl>>18)==HG_NPU_TX_MAX_LEN);
 assert(complete_both(tx,1,1)==1);finish(tx);
 assert(!hg_npu_tx_free(NULL));
 for(unsigned i=1;i<=skb_ids;i++)assert(frees[i]==1);
 printf("PASS: %u skbs freed exactly once; TX ABI, bounds, rollback, DMA ranges, dual host/token completion, no premature buffer reuse, nonlinear payload, budget/wrap, abort and model\n",skb_ids);
}
'''

with tempfile.TemporaryDirectory() as directory:
    tmp = Path(directory)
    header = '\n'.join(line for line in (source / 'hg_npu_tx.h').read_text().splitlines()
                       if not line.startswith('#include <linux/'))
    (tmp / 'hg_npu_tx.h').write_text(header)
    implementation = '\n'.join(line for line in (source / 'hg_npu_tx.c').read_text().splitlines()
                               if not line.startswith('#include <linux/'))
    (tmp / 'test.c').write_text(stub + implementation + harness)
    binary = tmp / 'test'
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-g',
                    str(tmp / 'test.c'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
    if args.sdk_header:
        references = json.loads((source / 'references.json').read_text())
        expected = next(item['sha256'] for item in references
                        if item['path'].endswith('/npu_host_adpt.h'))
        sdk_bytes = args.sdk_header.read_bytes()
        assert hashlib.sha256(sdk_bytes).hexdigest() == expected, 'SDK header hash mismatch'
        (tmp / 'sdk.h').write_bytes(sdk_bytes)
        (tmp / 'sdk-layout.c').write_text(r'''
#include <assert.h>
#include <stddef.h>
#define TCSUPPORT_NPU_WIFI_TX
#define TCSUPPORT_CPU_ARMV8_64
#include "sdk.h"
int main(void) {
 HOSTADPT_DMA_TX_DSCP_T d={0};
 assert(sizeof(d)==208 && offsetof(HOSTADPT_DMA_TX_DSCP_T,vnd_spec)==16);
 d.pkt_ctrl.done=1;d.pkt_ctrl.vnd_len=76;d.pkt_ctrl.len=8191;
 assert(d.word1==(1u|(76u<<1)|(8191u<<18)));
 assert(d.pkt_ctrl.reschedule==0);
}
''')
        sdk_binary = tmp / 'sdk-layout'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        str(tmp / 'sdk-layout.c'), '-o', str(sdk_binary)], check=True)
        subprocess.run([str(sdk_binary)], check=True)
        print('PASS: original pinned SDK descriptor size, offsets and TX control bit layout')
    if args.vendor_archive:
        digest = hashlib.sha256(args.vendor_archive.read_bytes()).hexdigest()
        assert digest == 'b029d7b43c498193092dc6a3c857361c8835ce34bb306561c550ac0539784a78'
        with tarfile.open(args.vendor_archive) as archive:
            token_header = archive.extractfile('mt_wifi/embedded/include/token.h').read().decode()
        declaration = re.search(r'typedef struct GNU_PACKED _CR4_TXP_MSDU_INFO\s*\{.*?\}\s*CR4_TXP_MSDU_INFO;',
                                token_header, re.S)[0]
        tmp.joinpath('txp.c').write_text('''#include <stdint.h>
#include <stddef.h>
#include <assert.h>
typedef uint8_t UINT8;
typedef uint16_t UINT16;
typedef uint32_t UINT32;
#define GNU_PACKED __attribute__((packed))
''' + declaration + '''
int main(void) {
 assert(sizeof(CR4_TXP_MSDU_INFO)==44);
 assert(32+offsetof(CR4_TXP_MSDU_INFO,msdu_token)==34);
}
''')
        txp_binary = tmp / 'txp'
        subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        str(tmp / 'txp.c'), '-o', str(txp_binary)], check=True)
        subprocess.run([str(txp_binary)], check=True)
        print('PASS: pinned vendor CR4 TXP size and token offset in 76-byte metadata')
