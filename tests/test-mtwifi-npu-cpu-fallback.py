#!/usr/bin/env python3
"""Exercise actual HG private-header and serialized PCI fallback functions."""
from pathlib import Path
import os
import re
import subprocess
import tarfile
import tempfile
import sys

root=Path(__file__).resolve().parents[1]
package=root/'local_packages/mtkwifi/mtwifi-an7581'

def function(code,name):
    m=re.search(r'^(?:static )?(?:struct [\w]+ \*|(?:unsigned )?[\w]+\s+\*?)[ \t]*'+name+r'\([^;]*?\)\n\{',code,re.M)
    assert m,name
    opening=code.index('{',m.start());depth=1;end=opening+1
    while depth:
        depth+=(code[end]=='{')-(code[end]=='}');end+=1
    return code[m.start():end]+'\n'

stub=r'''
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
typedef unsigned char UCHAR;typedef unsigned short USHORT;typedef unsigned short UINT16;
typedef unsigned int UINT32;typedef int INT;typedef uint32_t u32;typedef unsigned char u8;
typedef struct _TX_BLK {UCHAR *HeaderBuf;UINT32 HeaderBuffer[32];UCHAR resource_idx,TxFrameType;} TX_BLK;
typedef int MAC_TX_INFO;typedef int HTTRANSMIT_SETTING;
#define READ_ONCE(x) (x)
#define RTMP_IRQ_LOCK(l,f) do {(f)=0;assert(!pthread_mutex_lock(l));}while(0)
#define RTMP_IRQ_UNLOCK(l,f) do {(void)(f);assert(!pthread_mutex_unlock(l));}while(0)
#define TX_FRAG_FRAME 1
#define NDIS_STATUS_RESOURCES 3
struct hif_pci_tx_ring {pthread_mutex_t tx_lock;USHORT TxCpuIdx,TxSwFreeIdx,ring_size;struct {struct {void *AllocVa;} DmaBuf;} Cell[4];};
struct pci_hif_chip {unsigned max_ctxd_agg_num,ctxd_size_unit;};
struct _PCI_HIF_T {struct hif_pci_tx_ring ring[3];struct pci_hif_chip *main_hif_chip;};
typedef struct {void *hdev_ctrl;void *hg_npu_port;} RTMP_ADAPTER;
struct hg_npu_port {bool published,poisoned;u32 tx_res[2],slow_res;};
static struct _PCI_HIF_T hif;static RTMP_ADAPTER ad;static struct hg_npu_port port;
static u8 shared_header[128];static unsigned writes;
static struct hg_npu_port *hg_port(void *adapter) {return ((RTMP_ADAPTER *)adapter)->hg_npu_port;}
static struct _PCI_HIF_T *hc_get_hif_ctrl(void *control) {return control;}
static void *hc_get_hdev_privdata(void *control) {assert(control==&hif);return &ad;}
static struct hif_pci_tx_ring *pci_get_tx_ring_by_ridx(struct _PCI_HIF_T *h,unsigned id) {assert(id<3);return &h->ring[id];}
static int hg_mt_ct_hw_tx(RTMP_ADAPTER *adapter,TX_BLK *b) {
 (void)adapter;assert(b->resource_idx==2);struct hif_pci_tx_ring *r=&hif.ring[2];
 unsigned value=b->HeaderBuffer[0];for(unsigned i=0;i<32;i++)assert(((UINT32 *)b->HeaderBuf)[i]==value);
 memcpy(shared_header,b->HeaderBuf,sizeof(shared_header));sched_yield();
 for(unsigned i=0;i<32;i++)assert(((UINT32 *)shared_header)[i]==value);
 r->TxCpuIdx=(r->TxCpuIdx+1)%r->ring_size;r->TxSwFreeIdx=r->TxCpuIdx;writes++;return 0;
}
static int hg_mt_ct_mlme_hw_tx(RTMP_ADAPTER *adapter,UCHAR *info,MAC_TX_INFO *mi,HTTRANSMIT_SETTING *t,TX_BLK *b) {(void)info;(void)mi;(void)t;return hg_mt_ct_hw_tx(adapter,b);}
'''
harness=r'''
static void *worker(void *argument) {
 unsigned band=(uintptr_t)argument;TX_BLK b={0};
 for(unsigned iteration=0;iteration<5000;iteration++) {
  b.resource_idx=band;b.HeaderBuf=pci_get_tx_buf(&hif,&b,band,0);
  assert(b.HeaderBuf==(UCHAR *)b.HeaderBuffer&&b.resource_idx==2);
  unsigned marker=1+(band<<24)+iteration;
  for(unsigned i=0;i<32;i++)((UINT32 *)b.HeaderBuf)[i]=marker;
  sched_yield();
  if(iteration&1)assert(!mt_ct_hw_tx(&ad,&b));
  else assert(!mt_ct_mlme_hw_tx(&ad,NULL,NULL,NULL,&b));
 }
 return NULL;
}
int main(void) {
 ad.hdev_ctrl=&hif;ad.hg_npu_port=&port;port=(struct hg_npu_port){true,false,{0,1},2};
 for(unsigned i=0;i<3;i++) {hif.ring[i].ring_size=4;assert(!pthread_mutex_init(&hif.ring[i].tx_lock,NULL));for(unsigned j=0;j<4;j++)hif.ring[i].Cell[j].DmaBuf.AllocVa=shared_header;}
 TX_BLK b={0};unsigned long flags;
 assert(hg_mtwifi_npu_cpu_begin(&ad,&b,&flags)==1&&b.resource_idx==2);
 hg_mtwifi_npu_cpu_end(&ad,&b,flags);
 hif.ring[2].TxSwFreeIdx=1;assert(hg_mtwifi_npu_cpu_begin(&ad,&b,&flags)==-ENOSPC&&!writes);
 assert(mt_ct_hw_tx(&ad,&b)==NDIS_STATUS_RESOURCES&&!writes);
 hif.ring[2].TxSwFreeIdx=0;port.poisoned=true;
 assert(mt_ct_mlme_hw_tx(&ad,NULL,NULL,NULL,&b)==NDIS_STATUS_RESOURCES&&!writes);
 port.poisoned=false;pthread_t threads[2];
 for(unsigned i=0;i<2;i++)assert(!pthread_create(&threads[i],NULL,worker,(void *)(uintptr_t)i));
 for(unsigned i=0;i<2;i++)assert(!pthread_join(threads[i],NULL));
 assert(writes==10000);port.published=false;b.resource_idx=0;
 assert(hg_mtwifi_npu_cpu_begin(&ad,&b,&flags)==0);
 assert(pci_get_tx_buf(&hif,&b,0,0)==shared_header);
 puts("PASS: actual private header getter and data/management wrappers; concurrent band writers, descriptor lock, full-ring ownership retention, poisoned-port rejection and ordinary PCI behavior");
}
'''
if len(sys.argv)!=2:raise SystemExit('Usage: test-mtwifi-npu-cpu-fallback.py VENDOR_ARCHIVE')
with tempfile.TemporaryDirectory(prefix='hg-cpu-fallback-') as directory:
    path=Path(directory)
    with tarfile.open(sys.argv[1]) as archive:
        for member in archive.getmembers():
            if member.issym() or member.islnk() or Path(member.name).is_absolute() or '..' in Path(member.name).parts:
                raise ValueError('Unsafe archive')
        archive.extractall(path)
    for patch in sorted((package/'patches').glob('*.patch')):
        subprocess.run(['patch','--batch','--fuzz=0','-p1','-i',str(patch)],cwd=path,
                       stdout=subprocess.DEVNULL,check=True)
    lifecycle=(package/'experimental/vendor/hg_npu_lifecycle.c').read_text()
    pci=(path/'mt_wifi/embedded/common/hif_pci.c').read_text()
    tx=(path/'mt_wifi/embedded/common/cmm_mac_pci.c').read_text()
    actual='\n'.join(function(lifecycle,n) for n in ['hg_mtwifi_npu_transport','hg_mtwifi_npu_cpu_resource','hg_mtwifi_npu_cpu_begin','hg_mtwifi_npu_cpu_end'])
    actual+=function(pci,'pci_get_tx_buf')
    actual+=function(tx,'mt_ct_hw_tx')+function(tx,'mt_ct_mlme_hw_tx')
    (path/'test.c').write_text(stub+actual+harness)
    subprocess.run([os.environ.get('CC','cc'),'-std=gnu11','-Wall','-Wextra','-Werror','-pthread',
                    '-fsanitize=address,undefined','-fno-omit-frame-pointer',
                    str(path/'test.c'),'-o',str(path/'test')],check=True)
    subprocess.run([str(path/'test')],check=True,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
