#!/usr/bin/env python3
"""Execute the actual RV32 PPE channel code against mapped DMA/MMIO models."""
from pathlib import Path
import os,subprocess,tempfile
root=Path(__file__).resolve().parents[1]
exp=root/'local_packages/mtkwifi/mtwifi-an7581/experimental'
stub=r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
typedef uint32_t u32;typedef uint16_t u16;typedef uint8_t u8;typedef int32_t s32;
#define HG_MT7916_PPE 1
#define NPU_ADDR_MASK 0x40000000U
#define NPU_MBOX_SUCCESS 1
#define NPU_MBOX_EINVAL 2
#define REG32(p) (*(volatile u32 *)(uintptr_t)(p))
#define HG_FW_FENCE() __sync_synchronize()
#define TDMA_GLB_CFG 0x1ec0d000U
#define TDMA_RX_CFG 0x1ec0d004U
#define TDMA_RX_BASE_PTR(b) (0x1ec0d900U+16U*(b))
#define TDMA_TX_RING0_BASE 0x1ec0d800U
#define TDMA_TX_RING0_CFG 0x1ec0d804U
#define TDMA_TX_RING0_IDX 0x1ec0d808U
#define TDMA_TX_RING0_DMA_IDX 0x1ec0d80cU
#define PPE_WIFI_BUF_CNT 0x1ec0d040U
#define PPE_WIFI_BUF_WCID 0xffffU
#include "hg_npu_fw_abi.h"
#include "hg_npu_ppe_abi.h"
#include "hg_npu_ppe_packet.h"
static u32 locks[32],cycles,wifi_pkt_buf_addr=0x81031000,tdma_tx_sw_idx[2];
static u32 last_token,last_id,last_data,last_info,freed,host_copies,radio_count,radio_length;
static unsigned char radio_meta[76];static int host_room=1,tdma_full,radio_result;
#define csr_read(x) (++cycles)
#define npu_memset memset
#define npu_memcpy memcpy
static void hw_mutex_lock(u32 *m){assert(*m<32&&!locks[*m]);locks[*m]=1;}
static void hw_mutex_unlock(u32 *m){assert(locks[*m]);locks[*m]=0;}
static u32 wifi_pkt_va(u32 id){assert(id<5600);return 0x43000000U+id*4096;}
static u32 wifi_pkt_dma(u32 id){return wifi_pkt_va(id)+0x40000000U;}
static int hg_wifi_tx_ready(void){return 1;}
static u32 sram_buf_alloc(u32 type){assert(type==132||type==133);return type==132?0x3e810000:0x3e820000;}
static void tdma_tx_init(void){REG32(TDMA_TX_RING0_BASE)=0x1e810000;REG32(TDMA_TX_RING0_CFG)=1024;REG32(TDMA_TX_RING0_BASE+16)=0x1e818000;REG32(TDMA_TX_RING0_CFG+16)=1024;}
static s32 buf_id_alloc_hw(u32 type,u32 band){assert(!type&&band<2);return 2000;}
static void buf_id_free(u32 type,u32 band,u32 id){assert(!type&&band<2&&id<5600);freed++;}
static int tdma_tx_submit(u32 id,u32 length,u32 address,u32 band){assert(length==42&&band<2&&address==wifi_pkt_dma(id)+128);last_id=id;return tdma_full;}
static int hg_host_rx_room(u32 band,u32 count){assert(band<2&&count==1);return host_room;}
static int host_ring_submit(u32 physical,u16 length,u32 band,u16 hash,u8 reason,u8 fwd,u16 total,u8 last,u32 data){assert(physical>=0x80000000U&&length==total&&band<2&&!fwd&&last);host_copies++;last_data=data;last_info=hash|((u32)reason<<16);return 0;}
static int hg_wifi_radio_frame(u32 band,const void *metadata,u32 physical,u32 length,u32 token){assert(band<2&&physical>=0x80000000U);last_token=token;radio_count++;radio_length=length;memcpy(radio_meta,metadata,76);return radio_result;}
'''
harness=r'''
static void packet(u32 address){unsigned char *p=(void *)(uintptr_t)address;memset(p,0,42);p[0]=2;p[6]=4;p[12]=8;p[14]=0x45;p[17]=28;p[23]=17;p[39]=8;}
static struct hg_npu_ppe_control *setup(void){
 u32 msg[2+HG_PPE_CONFIG_WORDS]={0};struct hg_npu_ppe_config *c=(void *)(msg+2);
 hg_ppe_reset();memset((void *)0x41000000,0,0x4000000);memset((void *)0x1ec00000,0,0x100000);
 c->magic=HG_PPE_MAGIC;c->abi=HG_FW_ABI;c->epoch=7;c->control=0x81000000;
 c->ingress=0x81001000;c->ingress_count=256;c->capacity=2048;
 c->completions=0x81003000;c->completion_count=1024;c->stations=0x81008000;c->station_count=1024;
 c->buffers=0x81030000;c->buffer_count=768;c->tdma_count=128;c->token_first0=3072;c->token_first1=7168;c->token_count=1024;
 struct hg_npu_ppe_control *control=(void *)0x41000000;control->epoch=7;
 for(u32 i=0;i<768;i++)REG32(0x41030000+i*4)=0x81400000+i*2048;
 for(u32 i=0;i<256;i++)REG32(0x41001004+i*16)=0x81200000+i*2048;
 assert(hg_ppe_configure(msg,sizeof(msg),7,1)==NPU_MBOX_EINVAL);
 assert(hg_ppe_configure(msg,sizeof(msg),7,0)==NPU_MBOX_SUCCESS);
 assert(!hg_ppe_can_reset()&&hp.free_count==512);
 u32 run[3]={0,37,1};assert(hg_ppe_run(run,sizeof(run))==NPU_MBOX_SUCCESS&&hg_ppe_ready());
 return control;
}
static void receive(struct hg_npu_ppe_control *c){packet(0x41200000);REG32(0x41001008)=1U<<16;REG32(0x41001000)=(42U<<16)|1;c->ingress_producer=1;}
static void transmit_band(u32 band,u32 slot,u32 wcid,u32 bss){
 u32 id=hp.ring_ids[band][slot],addr=REG32(hp.table+4*id);packet((addr&0x3fffffffU)|NPU_ADDR_MASK);
 struct hg_npu_ppe_station *s=(void *)(uintptr_t)(hp.stations+wcid*128);memset(s,0,sizeof(*s));s->sequence=2;s->generation=1;s->flags=1;s->wcid=wcid;s->band=band;s->bss=bss;s->address[0]=2;s->overhead=32;
 u32 *w=(void *)s->metadata;w[1]=wcid|(band<<30);w[8]=0x80;s->metadata[36]=bss;
 REG32(hp.rx_ring+(band*128+slot)*32+16)=(wcid<<14)|(band<<25);REG32(hp.rx_ring+(band*128+slot)*32+24)=bss<<24;REG32(hp.rx_ring+(band*128+slot)*32+4)=0x80000000U|42;
}
static void transmit(u32 slot,u32 wcid){transmit_band(0,slot,wcid,0);}
int main(void){
 assert(mmap((void *)0x41000000,0x4000000,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)==(void *)0x41000000);
 assert(mmap((void *)0x1ec00000,0x100000,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)==(void *)0x1ec00000);
 assert(mmap((void *)0x3e800000,0x80000,PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_FIXED,-1,0)==(void *)0x3e800000);
 assert(HG_PPE_DATA_BSS(HG_PPE_DATA(3,1,127,1023,7))==127&&HG_PPE_DATA_BAND(HG_PPE_DATA(3,1,127,1023,7))==1);
 struct hg_npu_ppe_control *c=setup();
 receive(c);tdma_full=1;hg_ppe_poll();assert(!c->ingress_consumer&&!c->rx_live&&freed==1);tdma_full=0;
 hg_ppe_poll();assert(c->ingress_consumer==1&&c->rx_live==1&&!REG32(0x41001000));
 assert(hg_ppe_handle_return(last_id,0x0f0009,0));assert(c->rx_live==1);host_room=0;hg_ppe_poll();assert(c->rx_live==1&&!host_copies);
 host_room=1;hg_ppe_poll();assert(!c->rx_live&&host_copies==1&&(last_data&3)==3&&last_info==0xf0009);
 transmit(0,1);hg_ppe_poll();assert(radio_count==1&&last_token==3072&&c->tx_live==1&&hp.ring_ids[0][0]!=0&&hp.pending[0][0]);
 assert(radio_length==42&&(*(u32 *)radio_meta&0xffff)==74);
 assert(!hp.fault&&hp.free_count==511);
 REG32(hp.completions)=last_token;REG32(hp.completions+4)=7;c->done_producer=1;hg_ppe_poll();assert(!c->tx_live&&hp.free_count==512&&!hp.pending[0][0]);
 REG32(hp.completions+8)=last_token;REG32(hp.completions+12)=7;c->done_producer=2;hg_ppe_poll();assert(hp.free_count==512);
 transmit(1,1);radio_result=1;hg_ppe_poll();assert(!c->tx_live&&hp.free_count==512&&host_copies==2&&(last_data&3)==2);
 c->fence_request=9;transmit(2,1);hg_ppe_poll();assert(c->fence_ack==9&&hp.rx_head[0]==2);
 u32 run[3]={0,37,0};assert(hg_ppe_run(run,sizeof(run))==NPU_MBOX_SUCCESS);
 run[2]=2;assert(hg_ppe_run(run,sizeof(run))==NPU_MBOX_SUCCESS&&hg_ppe_can_reset()&&!hp.control);
 hg_ppe_poll();assert(hg_ppe_handle_return(99999,0,1));
 u32 get[2+HG_PPE_INFO_WORDS]={0};assert(hg_ppe_get(get,sizeof(get))==1&&get[2]==HG_PPE_MAGIC);
 c=setup();radio_result=0;transmit_band(1,0,1,127);hg_ppe_poll();assert(last_token==7168+128&&hp.pending[1][128]&&c->tx_live==1&&!hp.fault);
 c=setup();radio_result=1;transmit_band(1,0,1,127);hg_ppe_poll();assert(!c->tx_live&&HG_PPE_DATA_BSS(last_data)==127&&HG_PPE_DATA_BAND(last_data)==1);
 c=setup();transmit(0,1);radio_result=-1;hg_ppe_poll();assert(hp.fault==53&&c->tx_live==1&&hp.pending[0][0]&&hp.ring_ids[0][0]==0);
 c=setup();c->ingress_producer=256;hg_ppe_poll();assert(hp.fault==30);
 c=setup();receive(c);hg_ppe_poll();assert(c->rx_live==1);assert(hg_ppe_handle_return(last_id,0,1)&&!c->rx_live);
 assert(hg_ppe_handle_return(last_id,0,1)&&hp.fault==20);
 puts("PASS: actual firmware PPE ingress backpressure, unbound return, direct TX ownership, real MAC completion, duplicate rejection, CPU fallback, peer fence, final pointer retirement and DMA uncertainty retention");
}
'''
with tempfile.TemporaryDirectory(prefix='hg-fw-ppe-') as tmp:
 p=Path(tmp);code='\n'.join(l for l in (exp/'opennpu/files/hg_ppe.c').read_text().splitlines() if not l.startswith('#include'))
 (p/'test.c').write_text(stub+code+harness)
 subprocess.run([os.environ.get('CC','cc'),'-std=gnu11','-Wall','-Wextra','-Werror','-Wno-pointer-to-int-cast','-Wno-int-to-pointer-cast','-fsanitize=undefined','-fno-omit-frame-pointer','-I',str(exp/'airoha-rx'),str(p/'test.c'),'-o',str(p/'test')],check=True)
 subprocess.run([str(p/'test')],check=True,env={**os.environ,'UBSAN_OPTIONS':'halt_on_error=1'})
