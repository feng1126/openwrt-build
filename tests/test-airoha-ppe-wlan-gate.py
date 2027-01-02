#!/usr/bin/env python3
"""Execute new kernel PPE close-gate helpers with flow/SRAM fault models."""
from pathlib import Path
import os,re,subprocess,tempfile
r=Path(__file__).resolve().parents[1]
p=r/'patches/hg5585f-cu/kernel-patches/932-net-airoha-gate-and-drain-wireless-PPE-destinations.patch'
added='\n'.join(l[1:] for l in p.read_text().splitlines() if l.startswith('+') and not l.startswith('+++'))
def function(name):
 m=re.search(r'^static (?:bool|int) '+name+r'\(',added,re.M);assert m,name
 a=added.index('{',m.start());depth=1;i=a+1
 while depth:depth+=(added[i]=='{')-(added[i]=='}');i+=1
 return added[m.start():i]+'\n'
stub=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <stdio.h>
#define FIELD_GET(mask,v) (((v)&(mask))/((mask)&-(mask)))
#define FIELD_PREP(mask,v) (((v)*((mask)&-(mask)))&(mask))
#define AIROHA_FOE_IB1_BIND_PACKET_TYPE 0xf0U
#define AIROHA_FOE_IB1_BIND_STATE 3U
#define AIROHA_FOE_IB2_PSE_PORT 0xffU
#define AIROHA_FOE_STATE_BIND 2U
#define AIROHA_FOE_STATE_INVALID 0U
#define PPE_PKT_TYPE_BRIDGE 0U
#define PPE_PKT_TYPE_IPV6_ROUTE_3T 5U
#define FE_PSE_PORT_CDM4 4U
#define FLOW_TYPE_L2 1
#define FLOW_TYPE_L4 2
#define IS_ERR(p) ((uintptr_t)(p)>(uintptr_t)-4096)
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define ERR_PTR(e) ((void *)(intptr_t)(e))
typedef uint32_t u32;
struct airoha_foe_entry {u32 ib1;union {struct {u32 ib2;} bridge;struct {u32 padding[10],ib2;} l2b;struct {u32 padding[2],ib2;} ipv4;struct {u32 padding[4],ib2;} ipv6;};};
struct airoha_flow_table_entry {struct airoha_foe_entry data;unsigned hash;int type;struct airoha_flow_table_entry *l2_flows,*next;};
struct airoha_eth {int flow_table;bool native;};
static bool airoha_is_7581(struct airoha_eth *eth){return eth->native;}
struct airoha_ppe {bool wlan_tx_blocked;struct airoha_eth *eth;};
struct airoha_ppe_dev {void *priv;};struct rhashtable_iter {unsigned index;};
static int flow_offload_mutex,ppe_lock;static struct airoha_foe_entry hw[8];
static struct airoha_flow_table_entry *table[8];static unsigned count,commits,fail_hash,again;
static int walk_error,get_failure;
static void mutex_lock(int *p){assert(!*p);*p=1;}
static void mutex_unlock(int *p){assert(*p);*p=0;}
static void spin_lock_bh(int *p){assert(!*p);*p=1;}
static void spin_unlock_bh(int *p){assert(*p);*p=0;}
static struct airoha_foe_entry *airoha_ppe_foe_get_entry_locked(struct airoha_ppe *p,unsigned hash){(void)p;assert(ppe_lock&&hash<8);return get_failure?NULL:&hw[hash];}
static int airoha_ppe_foe_commit_entry(struct airoha_ppe *p,struct airoha_foe_entry *e,unsigned hash,bool rx){assert(p->wlan_tx_blocked&&ppe_lock&&!rx);assert(!(e->ib1&AIROHA_FOE_IB1_BIND_STATE));commits++;if(hash==fail_hash)return -ETIMEDOUT;hw[hash]=*e;return 0;}
static void rhashtable_walk_enter(int *table_arg,struct rhashtable_iter *i){(void)table_arg;assert(flow_offload_mutex);i->index=0;}
static int rhashtable_walk_start_check(struct rhashtable_iter *i){(void)i;return walk_error;}
static struct airoha_flow_table_entry *rhashtable_walk_next(struct rhashtable_iter *i){if(again){again=0;return ERR_PTR(-EAGAIN);}return i->index<count?table[i->index++]:NULL;}
static void rhashtable_walk_stop(struct rhashtable_iter *i){(void)i;}
static void rhashtable_walk_exit(struct rhashtable_iter *i){(void)i;}
#define hlist_for_each_entry(child,head,member) for(child=*(head);child;child=child->next)
'''
harness=r'''
static struct airoha_foe_entry wlan(unsigned type){struct airoha_foe_entry e={.ib1=(type<<4)|AIROHA_FOE_STATE_BIND};if(!type)e.bridge.ib2=4;else if(type>=5)e.ipv6.ib2=4;else e.ipv4.ib2=4;return e;}
int main(void){
 struct airoha_eth eth={0};struct airoha_ppe p={.eth=&eth};struct airoha_ppe_dev dev={.priv=&p};
 for(unsigned type=0;type<8;type++){struct airoha_foe_entry e=wlan(type);assert(airoha_ppe_foe_is_wlan_tx(&p,&e,false));if(!type)e.bridge.ib2=2;else if(type>=5)e.ipv6.ib2=2;else e.ipv4.ib2=2;assert(!airoha_ppe_foe_is_wlan_tx(&p,&e,false));}
 struct airoha_flow_table_entry l4={.data=wlan(1),.hash=0,.type=FLOW_TYPE_L4};
 struct airoha_flow_table_entry wired={.hash=1,.type=FLOW_TYPE_L4};
 struct airoha_flow_table_entry child={.hash=2},stale={.hash=3};
 struct airoha_flow_table_entry l2={.data=wlan(0),.hash=0xffff,.type=FLOW_TYPE_L2,.l2_flows=&child};child.next=&stale;
 hw[0]=wlan(1);hw[2]=wlan(5);hw[3]=(struct airoha_foe_entry){0};
 /* Native hardware IB2 is at a different offset from software templates. */
 eth.native=true;struct airoha_foe_entry native=wlan(0);
 native.l2b.ib2=4;native.bridge.ib2=2;
 assert(airoha_ppe_foe_is_wlan_tx(&p,&native,true)&&!airoha_ppe_foe_is_wlan_tx(&p,&native,false));
 native.l2b.ib2=2;native.bridge.ib2=4;
 assert(!airoha_ppe_foe_is_wlan_tx(&p,&native,true)&&airoha_ppe_foe_is_wlan_tx(&p,&native,false));
 hw[2]=wlan(0);hw[2].bridge.ib2=2;hw[2].l2b.ib2=4;
 table[0]=&l4;table[1]=&wired;table[2]=&l2;count=3;again=1;fail_hash=99;
 assert(!airoha_ppe_wlan_tx_gate(&dev,false)&&p.wlan_tx_blocked&&commits==2);
 assert(l4.hash==0xffff&&child.hash==0xffff&&stale.hash==0xffff&&wired.hash==1);
 assert(!airoha_ppe_wlan_tx_gate(&dev,true)&&!p.wlan_tx_blocked);
 l4.hash=0;hw[0]=wlan(1);fail_hash=0;
 assert(airoha_ppe_wlan_tx_gate(&dev,false)==-ETIMEDOUT&&p.wlan_tx_blocked&&l4.hash==0);
 fail_hash=99;get_failure=1;assert(airoha_ppe_wlan_tx_gate(&dev,false)==-EIO&&l4.hash==0);get_failure=0;
 walk_error=-ENOMEM;assert(airoha_ppe_wlan_tx_gate(&dev,false)==-ENOMEM&&p.wlan_tx_blocked);
 assert(!flow_offload_mutex&&!ppe_lock);
 puts("PASS: actual kernel PPE close gate, all entry formats, wireless-only L4/L2 invalidation, aged wired slot preservation, SRAM timeout retention and iterator failure propagation");
}
'''
with tempfile.TemporaryDirectory(prefix='hg-ppe-gate-') as tmp:
 t=Path(tmp);(t/'test.c').write_text(stub+''.join(function(n) for n in ['airoha_ppe_foe_is_wlan_tx','airoha_ppe_wlan_invalidate','airoha_ppe_wlan_tx_gate'])+harness)
 subprocess.run([os.environ.get('CC','cc'),'-std=gnu11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-omit-frame-pointer',str(t/'test.c'),'-o',str(t/'test')],check=True)
 subprocess.run([str(t/'test')],check=True,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
