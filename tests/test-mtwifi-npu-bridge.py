"""Apply the full driver patch chain and exercise the real NPU delivery bridge."""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
package = repo / 'local_packages/mtkwifi/mtwifi-an7581'
archive = Path(sys.argv[1]).resolve()
expected = re.search(r'^PKG_HASH:=(\w+)$', (package / 'Makefile').read_text(), re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected

stub = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stdarg.h>
typedef int INT;
typedef char RTMP_STRING;
#define TRUE 1
#define FALSE 0
#define READ_ONCE(x) (x)
#define module_param_string(...)
#define module_param_named(...)
#define MODULE_PARM_DESC(...)
typedef long long atomic64_t;
#define ATOMIC64_INIT(x) (x)
static void atomic64_inc(atomic64_t *p) {++*p;}
static long long atomic64_read(atomic64_t *p) {return *p;}
static char logs[16384];
static void pr_info(const char *format, ...) {
 va_list args;va_start(args,format);
 vsnprintf(logs+strlen(logs),sizeof(logs)-strlen(logs),format,args);va_end(args);
}
#define pr_info_ratelimited pr_info
typedef uint8_t u8,UINT8,UCHAR;
typedef uint32_t u32,UINT32;
struct sk_buff {unsigned char *data;unsigned len;bool nonlinear;};
struct hg_mtwifi_rx_context {void *adapter;u8 band;bool reordered;};
enum {fRX_HG_NPU_REORDERED=1<<24,fRX_AMSDU=2};
typedef struct {unsigned Flags,DataSize,band,bss_idx,wcid;void *pRxPacket,*FC,*pData;} RX_BLK;
enum {BAND0_RX_PCIE0=10,BAND1_RX_PCIE0=11,BAND1_RX_PCIE1=12,HIF_RX_DATA=1};
struct hif_pci_rx_ring {unsigned ring_attr,band_idx,ring_size,RxBufferSize,RxSwReadIdx,RxCpuIdx,RxDmaIdx;};
struct hif_pci_tx_ring {unsigned ring_attr,band_idx,ring_size,TxSwFreeIdx,TxCpuIdx,TxDmaIdx,tx_ring_full_cnt;};
struct _PCI_HIF_T {struct hif_pci_rx_ring rings[4];struct hif_pci_tx_ring tx[2];
 unsigned rx_res_num,tx_res_num,pci_hif_chip_num;void *slave_hif_chip,*rx_ring,*tx_ring;};
struct tr_counter {unsigned rx_invalid_pkt_len;};
struct tx_rx_ctl {struct tr_counter tr_cnt;};
typedef struct {struct _PCI_HIF_T *hdev_ctrl;unsigned flags;
 struct tx_rx_ctl tr_ctl;} RTMP_ADAPTER;
struct arch_ops {void *rx_pkt_process;};
static struct arch_ops ops={(void*)1};
static struct arch_ops *get_ops(void *p) {(void)p;return &ops;}
#define hc_get_hif_ctrl(p) (p)
#define hc_get_arch_ops(p) get_ops(p)
#define pci_get_rx_ring_by_ridx(h,i) (&(h)->rings[i])
#define pci_get_tx_ring_by_ridx(h,i) (&(h)->tx[i])
#define fRTMP_ADAPTER_START_UP 1
#define fRTMP_ADAPTER_HALT_IN_PROGRESS 2
#define fRTMP_ADAPTER_NIC_NOT_EXIST 4
#define RTMP_TEST_FLAG(p,f) ((p)->flags&(f))
#define RX_BLK_SET_FLAG(p,f) (p->Flags|=f)
#define RX_BLK_TEST_FLAG(p,f) (p->Flags&f)
#define skb_is_nonlinear(p) ((p)->nonlinear)
#define skb_trim(p,n) ((p)->len=(n))
#define EXPORT_SYMBOL_GPL(x)
#define VOID void
#define MAX_RX_PKT_LEN 4096
#define MTWF_DBG(...)
#define hex_dump(...)
static unsigned dropped,delivered,resource,flags,reordered,software_ba;
static void dev_kfree_skb_any(struct sk_buff *s) {dropped++;free(s->data);free(s);}
static void asic_rx_pkt_process(RTMP_ADAPTER *ad,unsigned i,RX_BLK *b,struct sk_buff *s) {
 (void)ad;delivered++;resource=i;flags=b->Flags;free(s->data);free(s);
}
static void indicate_rx_pkt(RTMP_ADAPTER *a,RX_BLK *b,unsigned i) {(void)a;(void)b;(void)i;reordered++;}
static void ba_reorder(RTMP_ADAPTER *a,RX_BLK *b,unsigned i) {(void)a;(void)b;(void)i;software_ba++;}
#define NDIS_STATUS_FAILURE 1
#define RELEASE_NDIS_PACKET(a,p,s) dev_kfree_skb_any(p)
'''

harness = r'''
static void put32(unsigned char *p,unsigned v) {for(unsigned i=0;i<4;i++)p[i]=v>>(8*i);}
static struct sk_buff *packet(unsigned band,unsigned type) {
 struct sk_buff *s=calloc(1,sizeof(*s));s->data=calloc(1,256);s->len=64;
 put32(s->data,(type<<27)|64);put32(s->data+4,band<<28);return s;
}
int main(void) {
 struct _PCI_HIF_T h={.rings={{HIF_RX_DATA,BAND1_RX_PCIE0},{0,0},
                          {HIF_RX_DATA,BAND0_RX_PCIE0},{HIF_RX_DATA,BAND1_RX_PCIE1}},
                         .rx_res_num=4,.slave_hif_chip=(void*)1,
                         .rx_ring=(void*)1,.tx_ring=(void*)1,.tx_res_num=1,.pci_hif_chip_num=2};
 RTMP_ADAPTER a={.hdev_ctrl=&h,.flags=fRTMP_ADAPTER_START_UP};
 struct hg_mtwifi_rx_context ctx={&a,0,true};
 hg_mtwifi_npu_receive(&ctx,packet(0,2),0,0);
 assert(delivered==1&&resource==2&&(flags&fRX_HG_NPU_REORDERED));
 ctx.band=1;ctx.reordered=false;
 hg_mtwifi_npu_receive(&ctx,packet(1,2),0,0);
 assert(delivered==2&&resource==3&&!flags);
 h.slave_hif_chip=NULL;
 hg_mtwifi_npu_receive(&ctx,packet(1,3),0,0);
 assert(delivered==3&&resource==0);
 hg_mtwifi_npu_receive(&ctx,packet(0,2),0,0); /* Wrong hardware band. */
 hg_mtwifi_npu_receive(&ctx,packet(1,7),0,0); /* Event must not free a HIF buffer. */
 hg_mtwifi_npu_receive(NULL,packet(1,2),0,0);
 a.flags|=fRTMP_ADAPTER_HALT_IN_PROGRESS;
 hg_mtwifi_npu_receive(&ctx,packet(1,2),0,0);a.flags=1;
 struct sk_buff *s=packet(1,2);s->nonlinear=true;
 hg_mtwifi_npu_receive(&ctx,s,0,0);
 s=packet(1,2);put32(s->data+4,(1u<<28)|(1u<<15)); /* Truncated group 5. */
 hg_mtwifi_npu_receive(&ctx,s,0,0);
 s=packet(1,2);put32(s->data,(2u<<27)|257); /* Packet length outside skb. */
 hg_mtwifi_npu_receive(&ctx,s,0,0);
 assert(dropped==7&&delivered==3);
 h.rings[0].band_idx=BAND0_RX_PCIE0;
 hg_mtwifi_npu_receive(&ctx,packet(1,2),0,0);assert(dropped==8);
 assert(hg_npu_bridge_submitted==3&&hg_npu_bridge_dropped==8);
 assert(!logs[0]); /* Default drop path never logs per-packet data. */
 hg_npu_debug=true;
 hg_mtwifi_npu_receive(&ctx,packet(1,7),0,0);
 assert(strstr(logs,"reason=unsupported_rmac"));logs[0]=0;
 h.rings[2].ring_size=512;h.rings[2].RxSwReadIdx=17;
 h.tx[0].ring_size=256;h.tx[0].tx_ring_full_cnt=7;
 assert(hg_mtwifi_npu_show(&a,NULL));
 assert(strstr(logs,"offload=disabled reason=no_backend_handoff"));
 assert(strstr(logs,"submitted=3 dropped=9"));
 assert(strstr(logs,"indices=cached_software"));
 assert(strstr(logs,"entries=512 buf_size=0 sw_read=17"));
 assert(strstr(logs,"dma_cached=0 full=7"));
 assert(h.rings[2].RxSwReadIdx==17&&h.tx[0].tx_ring_full_cnt==7);
 logs[0]=0;a.flags|=fRTMP_ADAPTER_HALT_IN_PROGRESS;
 assert(hg_mtwifi_npu_show(&a,NULL));
 assert(strstr(logs,"adapter_not_ready")&&!strstr(logs,"stage=rx-layout"));
 a.flags=1;assert(!hg_mtwifi_npu_show(NULL,NULL));
 logs[0]=0;RX_BLK ordinary={.DataSize=100,.band=1,.bss_idx=2,.wcid=7};
 hg_rx_drop_diag(&ordinary,"8023","not_allowed");assert(!logs[0]);
 hg_rx_debug=true;hg_rx_drop_diag(&ordinary,"8023","not_allowed");
 assert(strstr(logs,"HG_RX stage=drop path=8023 reason=not_allowed band=1 bss=2 wcid=7 len=100"));
 assert(ordinary.DataSize==100&&ordinary.wcid==7);
 /* Only explicitly NPU-reordered packets bypass software BA. */
 RX_BLK blk={.DataSize=128};
 indicate_ampdu_pkt(&a,&blk,0);assert(software_ba==1&&!reordered);
 blk.Flags=fRX_HG_NPU_REORDERED;
 indicate_ampdu_pkt(&a,&blk,0);assert(software_ba==1&&reordered==1);
 /* Every prefix of a valid grouped RMAC packet is rejected until complete. */
 unsigned char raw[256]={0};put32(raw,(2u<<27)|200);
 put32(raw+4,0xf800);put32(raw+8,3u<<14);
 for(unsigned n=0;n<200;n++)assert(hg_npu_rmac_validate(raw,n,0));
 assert(!hg_npu_rmac_validate(raw,200,0));
 memset(raw,0,sizeof(raw));put32(raw,(2u<<27)|34);raw[24]=0xd4;
 assert(!hg_npu_rmac_validate(raw,34,0)); /* ACK: ten-byte control header. */
 raw[24]=0x84;
 for(unsigned n=26;n<44;n++) {put32(raw,(2u<<27)|n);assert(hg_npu_rmac_validate(raw,n,0));}
 put32(raw,(2u<<27)|44);assert(!hg_npu_rmac_validate(raw,44,0)); /* BAR is twenty bytes. */
 raw[24]=0x94;
 for(unsigned n=26;n<52;n++) {put32(raw,(2u<<27)|n);assert(hg_npu_rmac_validate(raw,n,0));}
 put32(raw,(2u<<27)|52);assert(!hg_npu_rmac_validate(raw,52,0)); /* BA includes the bitmap. */
 raw[24]=0x88;raw[25]=0x83;put32(raw,(2u<<27)|59);
 assert(hg_npu_rmac_validate(raw,59,0)); /* Four addresses + QoS + HT. */
 put32(raw,(2u<<27)|60);assert(!hg_npu_rmac_validate(raw,60,0));

 puts("PASS: hardware-band selection, ownership/drop reasons, passive ring snapshots, RMAC groups and per-packet BA bypass");
}
'''

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(root)], check=True)
    for patch in sorted((package / 'patches').glob('*.patch')):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=root, stdout=subprocess.DEVNULL, check=True)
    includes = root / 'mt_wifi/embedded/include'
    wire = (includes / 'hg_npu_rx_wire.h').read_text()
    assert wire == (package / 'experimental/airoha-rx/hg_npu_rx_wire.h').read_text()
    ap = (root / 'mt_wifi/embedded/common/hif_pci.c').read_text()
    bridge = ap[ap.index('/* Diagnostics describe this implementation,'):ap.index('static BOOLEAN pci_rx_dma_done_handle(')]
    data = (root / 'mt_wifi/embedded/common/cmm_data.c').read_text()
    ba = data[data.index('VOID indicate_ampdu_pkt('):data.index('VOID de_fragment_data_pkt(')]
    ordinary = data[data.index('/* HG ordinary RX diagnostics.'):data.index('VOID dev_rx_802_3_data_frm(')]
    he = (root / 'mt_wifi/embedded/mgmt/mgmt_he.c').read_text()
    assert 'static bool hg_bw_beacon_debug;' in he
    assert 'if (READ_ONCE(hg_bw_beacon_debug) &&' in he
    code = root / 'test.c'
    code.write_text(stub + wire + (includes / "hg_npu_vendor.h").read_text() + bridge + ba + ordinary + harness)
    binary = root / 'test'
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-missing-field-initializers',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-g',
                    str(code), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
