#!/usr/bin/env python3
"""Execute the vendor lifecycle with fault-injected firmware/MMIO/providers."""
from pathlib import Path
import os
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental'
code = (source / 'vendor/hg_npu_lifecycle.c').read_text()

def function(name):
    m = re.search(r'^(?:static )?(?:struct [\w]+ \*|(?:unsigned )?[\w]+\s+\*?)[ \t]*' + name + r'\([^;]*?\)\n\{', code, re.M)
    assert m, name
    start = m.start()
    opening = code.index('{', m.start())
    depth = 1
    end = opening + 1
    while depth:
        depth += (code[end] == '{') - (code[end] == '}')
        end += 1
    return code[start:end] + '\n'

stub = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef uint32_t u32;typedef uint8_t u8;typedef uint32_t __le32;
typedef uint64_t dma_addr_t;typedef int spinlock_t;typedef struct {int unused;} TX_BLK;
#define __iomem
#define DBDC_BAND_NUM 2
#define PACKET_TYPE_NUM 2
#define WMM_QUE_NUM 4
#define THIS_MODULE ((void *)1)
#define HZ 100
#define GFP_KERNEL 0
#define HG_NPU_TX_MT7916_META_LEN 76
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x,v) ((x)=(v))
#define lower_32_bits(x) ((u32)(x))
#define RTMP_SET_FLAG(a,f) ((a)->flags|=(f))
#define fRTMP_ADAPTER_NIC_NOT_EXIST 1
#define pr_err_ratelimited(...) ((void)0)
#define rcu_assign_pointer(p,v) ((p)=(v))
#define synchronize_rcu() ((void)0)
#define kfree(p) free(p)
#define spin_lock_irqsave(l,f) ((void)(l),(f)=0)
#define spin_unlock_irqrestore(l,f) ((void)(l),(void)(f))
struct mutex {int unused;};struct delayed_work {int unused;};
struct pci_dev {u32 base;bool master;};
struct pci_hif_chip {u32 int_enable_mask,intDisableMask;};
struct hif_pci_rx_ring {u32 hw_desc_base,hw_int_mask;};
struct hif_pci_tx_ring {u32 hw_desc_base,hw_int_mask,ring_size;};
struct _PCI_HIF_T {u8 swq_to_tx_ring[2][2][4];};
typedef struct {void *hg_npu_port,*hg_npu_route,*hdev_ctrl;char hg_npu_reason[40];u32 flags;} RTMP_ADAPTER;
struct hg_mtwifi_rx_context {void *adapter;u8 band;bool reordered;};
struct regmap {u32 values[128];};
struct airoha_npu {struct regmap *regmap;};
struct hg_npu_rx_desc {char data[24];};struct hg_npu_tx_desc {char data[208];};
struct hg_npu_rx_layout {dma_addr_t descriptors;u32 count,capacity;};
struct hg_npu_tx_layout {dma_addr_t descriptors;u32 count,capacity;};
struct hg_npu_backend {bool armed,running,paused,quiesced;u32 outstanding;int io_error;};
struct hg_npu_backend_state {bool armed,running,paused,quiesced;int io_error;struct {u32 outstanding;} tx;};
struct hg_npu_route {bool active;};
struct hg_npu_fw {struct airoha_npu *npu;u32 epoch;};
struct hg_npu_wfdma {void *bar;u32 bar_size,glo_cfg,irq_mask,rx_ring,rx_irq_bit;bool published;};
enum airoha_npu_wlan_set_cmd {WLAN_FUNC_SET_WAIT_PCIE_ADDR=0,WLAN_FUNC_SET_WAIT_DESC=1,WLAN_FUNC_SET_WAIT_DRIVER_MODEL=5,WLAN_FUNC_SET_WAIT_PKT_BUF_ADDR=8,WLAN_FUNC_SET_WAIT_IS_TEST_NOBA=9,WLAN_FUNC_SET_WAIT_IS_FORCE_TO_CPU=12,WLAN_FUNC_SET_WAIT_PCIE_PORT_TYPE=14};
#define WLAN_FUNC_GET_WAIT_RXDESC_BASE 4
struct airoha_ppe_dev {int unused;};struct hg_npu_ppe {int unused;};
static int fail_ppe_start,fail_ppe_stop;
static int airoha_ppe_dev_wlan_tx_gate(struct airoha_ppe_dev *p,bool enable){(void)p;(void)enable;return 0;}
static void airoha_ppe_put_dev(struct airoha_ppe_dev *p){(void)p;}
static void hg_npu_ppe_gate_ingress(struct hg_npu_ppe *p,bool enable){(void)p;(void)enable;}
static int hg_npu_ppe_pause(struct hg_npu_ppe *p){(void)p;return 0;}
static int hg_npu_ppe_mark_quiesced(struct hg_npu_ppe *p){(void)p;return 0;}
static int hg_npu_ppe_free(struct hg_npu_ppe *p){(void)p;return 0;}
static void hg_npu_ppe_invalidate_stations(struct hg_npu_ppe *p){(void)p;}
static u32 hg_npu_ppe_request_fence(struct hg_npu_ppe *p){(void)p;return 1;}
static bool hg_npu_ppe_fence_acked(struct hg_npu_ppe *p,u32 request){(void)p;return request==1;}
static void hg_npu_ppe_release_fence(struct hg_npu_ppe *p){(void)p;}
static bool hg_npu_poisoned;
static unsigned pins,clear_master_calls,pauses,frees,pool_frees,fw_stops,arm_calls,write_calls;
static int fail_arm,fail_write,fail_stop,fail_radio_stop,auto_complete;
static bool fw_running,host_empty=true;
static char trace[1000];static unsigned trace_pos;
static void mark(char c) {assert(trace_pos+1<sizeof(trace));trace[trace_pos++]=c;trace[trace_pos]=0;}
static void mutex_lock(struct mutex *m) {(void)m;}
static void mutex_unlock(struct mutex *m) {(void)m;}
static void cancel_delayed_work_sync(struct delayed_work *w) {(void)w;mark('C');}
static void queue_delayed_work(void *q,struct delayed_work *w,unsigned delay) {(void)q;(void)w;(void)delay;}
#define system_wq NULL
static void usleep_range(unsigned a,unsigned b) {(void)a;(void)b;}
static void udelay(unsigned n) {(void)n;}
static void strscpy(char *d,const char *s,size_t n) {snprintf(d,n,"%s",s);}
static void pci_clear_master(struct pci_dev *p) {p->master=false;clear_master_calls++;}
static u32 pci_resource_start(struct pci_dev *p,unsigned i) {(void)i;return p->base;}
static bool try_module_get(void *m) {(void)m;pins++;return true;}
static void module_put(void *m) {(void)m;assert(pins);pins--;}
static struct _PCI_HIF_T *hc_get_hif_ctrl(void *h) {return h;}
static void chip_interrupt_disable(RTMP_ADAPTER *ad) {(void)ad;mark('I');}
static void hif_free_irq(void *h) {(void)h;mark('F');}
static void hif_reset_task_group(void *h) {(void)h;mark('D');}
static int hif_init_task_group(void *h) {(void)h;mark('T');return 0;}
static int hif_register_irq(void *h) {(void)h;mark('R');return 0;}
static int hg_npu_backend_arm(struct hg_npu_backend *b) {if(++arm_calls==(unsigned)fail_arm)return -EIO;b->armed=true;mark('A');return 0;}
static int hg_npu_backend_run(struct hg_npu_backend *b) {assert(b->armed&&fw_running);b->running=true;mark('B');return 0;}
static int hg_npu_backend_pause(struct hg_npu_backend *b) {b->running=false;b->paused=true;pauses++;mark('P');return 0;}
static void hg_npu_backend_get_layout(struct hg_npu_backend *b,struct hg_npu_rx_layout *r,struct hg_npu_tx_layout *t) {(void)b;*r=(struct hg_npu_rx_layout){0x81000000,512,3500};*t=(struct hg_npu_tx_layout){0x82000000,1024,3500};}
static void hg_npu_backend_get_state(struct hg_npu_backend *b,struct hg_npu_backend_state *s) {if(auto_complete&&b->outstanding)b->outstanding--;memset(s,0,sizeof(*s));s->io_error=b->io_error;s->tx.outstanding=b->outstanding;}
static int hg_npu_backend_mark_quiesced(struct hg_npu_backend *b) {assert(b->paused&&!fw_running&&!b->outstanding);b->quiesced=true;mark('Q');return 0;}
static int hg_npu_backend_free(struct hg_npu_backend *b) {assert(!b->armed||(b->paused&&b->quiesced));frees++;mark('X');return 0;}
static int hg_npu_backend_host_tx_empty(struct hg_npu_backend *b) {return b->running?host_empty:-ESHUTDOWN;}
static void hg_npu_route_deactivate(struct hg_npu_route *r) {r->active=false;mark('G');}
static int hg_npu_route_activate(struct hg_npu_route *r,struct hg_npu_fw *f) {(void)f;assert(fw_running);r->active=true;mark('E');return 0;}
static int hg_npu_route_resume(struct hg_npu_route *r) {r->active=true;mark('e');return 0;}
static int hg_npu_route_free(struct hg_npu_route *r) {assert(!r->active);mark('x');return 0;}
static void airoha_npu_put(struct airoha_npu *n) {(void)n;}
static int regmap_write(struct regmap *m,u32 reg,u32 v) {assert(reg>=0x30d000&&reg<0x30d200);if(++write_calls==(unsigned)fail_write)return -EIO;m->values[(reg-0x30d000)/4]=v;mark('W');return 0;}
static int regmap_read(struct regmap *m,u32 reg,u32 *v) {*v=m->values[(reg-0x30d000)/4];return 0;}
static u32 readl(void *p) {return *(u32 *)p;}
static void writel(u32 v,void *p) {*(u32 *)p=v;}
static int hg_npu_fw_start(struct hg_npu_fw *f) {(void)f;fw_running=true;mark('S');return 0;}
static int hg_npu_fw_stop_workers(struct hg_npu_fw *f) {(void)f;fw_stops++;mark('s');if(fail_stop)return -ETIMEDOUT;fw_running=false;return 0;}
static int hg_npu_wfdma_stop(struct hg_npu_wfdma *w) {if(fail_radio_stop)return -ETIMEDOUT;*(u32 *)(w->bar+w->glo_cfg)&=~0xfU;mark('H');return 0;}
static int hg_npu_wfdma_take_rx(struct hg_npu_wfdma *w,struct hg_npu_fw *f,dma_addr_t d,u32 n) {(void)f;assert(!fw_running&&n==1536);writel(d,w->bar+w->rx_ring);writel(n,w->bar+w->rx_ring+4);w->published=true;return 0;}
static int airoha_npu_wlan_send_msg(struct airoha_npu *n,u32 band,enum airoha_npu_wlan_set_cmd cmd,void *v,unsigned bytes,int gfp) {(void)n;(void)band;(void)cmd;(void)v;(void)gfp;assert(bytes==4);return 0;}
static int airoha_npu_wlan_get_msg(struct airoha_npu *n,u32 band,int cmd,void *v,unsigned bytes,int gfp) {(void)n;(void)cmd;(void)gfp;assert(bytes==4);*(u32 *)v=0x1e800000+band*0x10000;return 0;}
'''
mock = r'''
static int hg_ppe_start(struct hg_npu_port *p){p->ppe_published=true;return fail_ppe_start?-EIO:0;}
static int hg_ppe_stop(struct hg_npu_port *p){(void)p;return fail_ppe_stop?-ETIMEDOUT:0;}
static void hg_ppe_fold_stats(struct hg_npu_port *p){(void)p;}
static void hg_free_pools(struct hg_npu_port *p) {assert(p->quiet&&!p->poisoned);pool_frees++;mark('f');}
static int hg_npu_fw_configure_tx(struct hg_npu_fw *f,u32 band,const struct hg_npu_fw_tx_config *cfg) {assert(!fw_running&&f->epoch==1&&cfg->token_first==(band?6144U:2048U));return 0;}
void hg_mtwifi_npu_peer_unfence(void *adapter);
'''
harness = r'''
static RTMP_ADAPTER ad;
static struct _PCI_HIF_T hif;
static struct airoha_npu npu;
static struct regmap regs;
static struct hg_npu_backend backend[2];
static struct hg_npu_route route;
static struct pci_dev pci[2];
static struct pci_hif_chip chips[2];
static struct hif_pci_rx_ring rx[2];
static struct hif_pci_tx_ring tx[2];
static u32 mmio[2][256];
static struct hg_npu_port *setup(void) {
 struct hg_npu_port *p=calloc(1,sizeof(*p));assert(p);
 memset(&ad,0,sizeof(ad));memset(&hif,0,sizeof(hif));memset(&regs,0,sizeof(regs));
 memset(backend,0,sizeof(backend));memset(mmio,0,sizeof(mmio));route.active=false;
 pins=clear_master_calls=pauses=frees=pool_frees=fw_stops=arm_calls=write_calls=trace_pos=0;trace[0]=0;
 fail_ppe_start=fail_ppe_stop=fail_arm=fail_write=fail_stop=fail_radio_stop=auto_complete=0;hg_npu_poisoned=fw_running=false;host_empty=true;
 ad.hg_npu_port=p;ad.hg_npu_route=&route;ad.hdev_ctrl=&hif;p->ad=&ad;p->npu=&npu;npu.regmap=&regs;
 p->fw=(struct hg_npu_fw){&npu,1};p->route=&route;p->slow_res=2;p->page_table_dma=0x83000000;
 p->stride=256;p->parse_length=32;p->port_type=2;
 for(unsigned i=0;i<2;i++) {
  pci[i]=(struct pci_dev){i?0x20000000:0x24000000,true};chips[i]=(struct pci_hif_chip){~0U,0};
  rx[i]=(struct hif_pci_rx_ring){0x100,1U<<i};tx[i]=(struct hif_pci_tx_ring){0x200,1U<<(i+2),2048};
  p->pci[i]=&pci[i];p->chip[i]=&chips[i];p->rx[i]=&rx[i];p->tx[i]=&tx[i];
  p->tx_res[i]=p->rx_res[i]=i;p->backend[i]=&backend[i];
  p->dma[i]=(struct hg_npu_wfdma){mmio[i],sizeof(mmio[i]),0x20,0x24,0x100,1U<<i,false};
  p->tx_desc_dma[i]=0x84000000+i*0x10000;p->txwi_dma[i]=0x85000000+i*0x100000;
  mmio[i][0x20/4]=5;mmio[i][0x100/4]=0x86000000;mmio[i][0x104/4]=1536;mmio[i][0x108/4]=1535;
 }
 return p;
}
int main(void) {
 struct hg_npu_port *p=setup();assert(!hg_mtwifi_npu_preflight(&ad));
 assert(!hg_mtwifi_npu_start(&ad)&&p->active&&p->published&&pins==1&&route.active);
 assert(strstr(trace,"AAIFDHH")&&strstr(trace,"SBBETR"));
 assert(hg_mtwifi_npu_owns_rx(&ad,0)&&hg_mtwifi_npu_cpu_resource(&ad,1)==2&&hg_mtwifi_npu_cpu_resource(&ad,3)==3);
 assert(!hg_mtwifi_npu_peer_fence(&ad)&&!route.active&&p->peer_fences==1);
 assert(!hg_mtwifi_npu_peer_fence(&ad)&&p->peer_fences==2);
 hg_mtwifi_npu_peer_unfence(&ad);assert(!route.active);
 hg_mtwifi_npu_peer_unfence(&ad);assert(route.active&&!p->peer_fences);
 backend[0].outstanding=3;backend[1].outstanding=2;auto_complete=1;
 assert(!hg_mtwifi_npu_quiesce(&ad)&&p->quiet&&!p->poisoned&&fw_stops==1&&!fw_running&&pauses==2);
 assert(!mmio[0][0x100/4]&&!mmio[0][0x104/4]&&!mmio[1][0x200/4]&&!mmio[1][0x204/4]);
 assert(!hg_mtwifi_npu_peer_fence(&ad));hg_mtwifi_npu_peer_unfence(&ad);
 assert(!hg_mtwifi_npu_release(&ad)&&!ad.hg_npu_port&&!ad.hg_npu_route&&!pins&&pool_frees==1&&frees==2);
 /* Prepublication arm failure can release every owned allocation. */
 p=setup();fail_arm=2;assert(hg_mtwifi_npu_start(&ad)==-EIO&&!p->published&&p->quiet&&!p->poisoned);
 assert(!hg_mtwifi_npu_release(&ad)&&pool_frees==1&&!pins);
 /* Every partial host-ring publication error retains allocations. */
 for(int i=1;i<=16;i++) {
  p=setup();fail_write=i;assert(hg_mtwifi_npu_start(&ad)==-EIO&&p->published&&p->poisoned);
  assert(hg_mtwifi_npu_release(&ad)==-EBUSY&&!pool_frees&&pins==1&&clear_master_calls==2);
  assert(hg_mtwifi_npu_preflight(&ad)==-EIO);free(p); /* simulated reboot */
 }
 p=setup();assert(!hg_mtwifi_npu_start(&ad));backend[0].outstanding=1;
 assert(hg_mtwifi_npu_quiesce(&ad)==-ETIMEDOUT&&p->poisoned&&!fw_stops&&!pool_frees);
 assert(hg_mtwifi_npu_release(&ad)==-EBUSY);free(p);
 p=setup();assert(!hg_mtwifi_npu_start(&ad));fail_stop=1;
 assert(hg_mtwifi_npu_quiesce(&ad)==-ETIMEDOUT&&p->poisoned&&fw_stops==1);
 assert(hg_mtwifi_npu_release(&ad)==-EBUSY&&!pool_frees);free(p);
 p=setup();assert(!hg_mtwifi_npu_start(&ad));fail_radio_stop=1;
 assert(hg_mtwifi_npu_quiesce(&ad)==-ETIMEDOUT&&p->poisoned&&!pool_frees);free(p);
 p=setup();assert(!hg_mtwifi_npu_start(&ad));mmio[0][0x208/4]=1;
 assert(hg_mtwifi_npu_peer_fence(&ad)==-EIO&&p->poisoned&&!route.active&&!p->peer_fences);free(p);
 p=setup();assert(!hg_mtwifi_npu_start(&ad));
 assert(hg_mtwifi_npu_reset_guard(&ad)==-EBUSY&&p->poisoned&&!route.active);free(p);
 p=setup();fail_ppe_start=1;assert(hg_mtwifi_npu_start(&ad)==-EIO&&p->poisoned&&p->ppe_published);assert(hg_mtwifi_npu_release(&ad)==-EBUSY);free(p);
 p=setup();assert(!hg_mtwifi_npu_start(&ad));fail_ppe_stop=1;assert(hg_mtwifi_npu_quiesce(&ad)==-ETIMEDOUT&&p->poisoned&&!fw_stops);assert(hg_mtwifi_npu_release(&ad)==-EBUSY);free(p);
 puts("PASS: actual vendor lifecycle; ordered handoff, dual-completion drain, peer fences, permanent detach, prepublication rollback, partial publication retention, stop/idle failure quarantine and reset guard");
}
'''
functions = ['hg_port','hg_reason','hg_dma_address_ok','hg_send','hg_poison','hg_mtwifi_npu_preflight',
             'hg_reg_write','hg_radio_write','hg_publish_host','hg_configure_radio',
             'hg_mtwifi_npu_start','hg_mtwifi_npu_quiesce','hg_mtwifi_npu_release',
             'hg_mtwifi_npu_owns_rx','hg_mtwifi_npu_cpu_resource','hg_mtwifi_npu_reset_guard',
             'hg_mtwifi_npu_peer_fence','hg_mtwifi_npu_peer_unfence']
context = code[code.index('struct hg_pool_page'):code.index('\nstatic void hg_ppe_fold_stats')]
with tempfile.TemporaryDirectory(prefix='hg-npu-life-') as directory:
    path = Path(directory)
    (path / 'abi.h').write_text((source / 'airoha-rx/hg_npu_fw_abi.h').read_text() + (source / 'airoha-rx/hg_npu_ppe_abi.h').read_text())
    (path / 'test.c').write_text(stub + '\n#include "abi.h"\n' + context + mock +
                               '\n'.join(function(n) for n in functions) + harness)
    subprocess.run([os.environ.get('CC','cc'),'-std=gnu11','-Wall','-Wextra','-Werror',
                    '-fsanitize=address,undefined','-fno-omit-frame-pointer',
                    str(path/'test.c'),'-o',str(path/'test')],check=True)
    subprocess.run([str(path/'test')],check=True,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
