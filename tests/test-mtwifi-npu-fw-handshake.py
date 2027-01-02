"""Execute matched firmware/host control code; ACK alone must not permit stop."""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
experimental = root / 'local_packages/mtkwifi/mtwifi-an7581/experimental'
host = experimental / 'airoha-rx'
firmware = experimental / 'opennpu/files'

stub = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <stdio.h>
typedef uint32_t u32;
#define static_assert _Static_assert
#define EXPORT_SYMBOL_GPL(x)
#define GFP_KERNEL 0
#define IS_REACHABLE(x) 1
#define HG_MT7916_TRANSPORT 1
#define HG_FW_FENCE() __asm__ volatile("" ::: "memory")
#define NPU_MBOX_SUCCESS 1
#define NPU_MBOX_EINVAL 2
#define NPU_MBOX_ENODEV 4
#define AIROHA_NPU_WLAN_MT7916 3
#define NPU_ADDR_MASK 0x40000000U
#define REG32(p) test_register(p)
static u32 pool_pages[5600];
static u32 test_register(u32 p) {assert(p>=0x41000000U&&p<0x41000000U+sizeof(pool_pages)&&!(p&3));return pool_pages[(p-0x41000000U)/4];}
enum airoha_npu_wlan_set_cmd {WLAN_FUNC_SET_WAIT_NPU_INIT_DONE=2};
enum airoha_npu_wlan_get_cmd {DUMMY_GET=0,WLAN_FUNC_GET_WAIT_NPU_VERSION=10};
struct airoha_npu {struct {void *wlan_send_msg,*wlan_get_msg;} ops;};
static u32 wifi_driver_model=3,rxd_2g_init_done=1,rxd_5g_init_done=1,wifi_pkt_buf_addr;
static unsigned get_calls,set_calls,sleeps,host_init_fail,never_ack,no_effect;
static int read_error,write_error,alter_magic,alter_epoch;
static int hostadpt_rx_init(unsigned band) {return host_init_fail==band+1;}
static unsigned get_hartid(void) {return 1;}
static void npu_dbg_poll(void) {assert(!"worker loop must not run in host model");}
static void hg_wifi_tx_reset(void) {}
static void buf_mgr_init(void) {}
static int hg_ppe_can_reset(void){return 1;}
static void hg_ppe_reset(void){}
static unsigned hg_ppe_ready(void){return 0;}
static int hg_ppe_configure(u32 *m,u32 bytes,u32 epoch,u32 running){(void)m;(void)bytes;(void)epoch;(void)running;return NPU_MBOX_SUCCESS;}
static unsigned tx_ready;
static unsigned hg_wifi_tx_ready(void) {return tx_ready;}
static int hg_wifi_tx_configure(u32 *msg,u32 bytes,u32 epoch,u32 running) {
 (void)msg;(void)bytes;(void)epoch;(void)running;return NPU_MBOX_EINVAL;
}
static void usleep_range(unsigned a,unsigned b) {(void)a;(void)b;sleeps++;}
'''

transport = r'''
static int airoha_npu_wlan_get_msg(struct airoha_npu *npu,int band,
 enum airoha_npu_wlan_get_cmd cmd,void *data,int len,int gfp) {
 (void)npu;(void)gfp;assert(!band);get_calls++;
 if(read_error)return read_error;
 if(cmd==WLAN_FUNC_GET_WAIT_NPU_VERSION) {
  assert(len==4);*(u32*)data=HG_FW_VERSION;return 0;
 }
 assert(cmd==HG_FW_GET&&len==32);
 if(hg_retired&&!never_ack) {
  /* Workers acknowledge on separate polls; STOP acceptance is not enough. */
  for(unsigned i=1;i<=3&&i<=sleeps;i++)hg_fw_checkpoint(&hg_gate,i);
 }
 u32 msg[10]={0};assert(hg_wifi_mail_get(msg,sizeof(msg))==NPU_MBOX_SUCCESS);
 memcpy(data,msg+2,len);
 struct hg_npu_fw_status *s=data;
 if(alter_magic)s->magic^=1;
 if(alter_epoch)s->epoch++;
 return 0;
}
static int airoha_npu_wlan_send_msg(struct airoha_npu *npu,int band,
 enum airoha_npu_wlan_set_cmd cmd,void *data,int len,int gfp) {
 (void)npu;(void)gfp;assert(!band&&len<=12);set_calls++;
 if(write_error)return write_error;
 u32 msg[5]={0};memcpy(msg+2,data,len);
 if(no_effect)return 0;
 int ret=(unsigned)cmd==HG_FW_SET?hg_wifi_mail_set(msg,len+8):hg_wifi_start_stop(msg);
 return ret==NPU_MBOX_SUCCESS?0:-EINVAL;
}
'''

harness = r'''
int main(void) {
 struct airoha_npu npu={.ops={(void*)1,(void*)1}};
 struct hg_npu_fw fw={0};struct hg_npu_fw_status s;
 hg_wifi_boot_ready();
 assert(!hg_npu_fw_query(&npu,&s)&&s.magic==HG_FW_MAGIC&&!s.epoch);
 alter_magic=1;unsigned sent=set_calls;
 assert(hg_npu_fw_configure(&fw,&npu,1)==-EOPNOTSUPP&&set_calls==sent);
 alter_magic=0;assert(hg_npu_fw_configure(&fw,&npu,0)==-EINVAL);
 write_error=-ETIMEDOUT;assert(hg_npu_fw_configure(&fw,&npu,1)==-ETIMEDOUT&&!fw.npu);
 write_error=0;assert(!hg_npu_fw_configure(&fw,&npu,1)&&fw.epoch==1);
 rxd_2g_init_done=rxd_5g_init_done=1;
 u32 pool[3]={0,0,0x81000000};
 for(unsigned i=0;i<5600;i++)pool_pages[i]=0x83000000+i*4096;
 pool[2]++;assert(hg_wifi_mail_pool(pool)==NPU_MBOX_EINVAL&&!wifi_pkt_buf_addr);
 pool[2]--;pool[0]=1;assert(hg_wifi_mail_pool(pool)==NPU_MBOX_EINVAL);pool[0]=0;
 pool_pages[5599]++;assert(hg_wifi_mail_pool(pool)==NPU_MBOX_EINVAL&&!wifi_pkt_buf_addr);
 pool_pages[5599]--;assert(hg_wifi_mail_pool(pool)==NPU_MBOX_SUCCESS&&wifi_pkt_buf_addr==0x81000000);
 wifi_pkt_buf_addr=0; /* START must require a complete pool too. */
 assert(hg_npu_fw_configure(&fw,&npu,2)==-EALREADY);
 assert(!hg_fw_checkpoint(&hg_gate,1)&&!hg_fw_checkpoint(&hg_gate,2));
 assert(hg_fw_stopped(&hg_gate)!=HG_FW_WORKERS);
 assert(!hg_fw_checkpoint(&hg_gate,3)&&hg_fw_stopped(&hg_gate)==HG_FW_WORKERS);
 /* Missing radio setup or either host queue must reject START. */
 wifi_driver_model=2;assert(hg_npu_fw_start(&fw)==-EINVAL&&!hg_gate.run);
 wifi_driver_model=3;rxd_5g_init_done=0;assert(hg_npu_fw_start(&fw)==-EINVAL);
 rxd_5g_init_done=1;host_init_fail=2;assert(hg_npu_fw_start(&fw)==-EINVAL);
 host_init_fail=0;assert(hg_npu_fw_start(&fw)==-EINVAL);
 tx_ready=1;assert(hg_npu_fw_start(&fw)==-EINVAL);
 wifi_pkt_buf_addr=0x81000000;no_effect=1;assert(hg_npu_fw_start(&fw)==-EPROTO);
 no_effect=0;assert(!hg_npu_fw_start(&fw));
 for(unsigned i=1;i<=3;i++)assert(hg_fw_checkpoint(&hg_gate,i));
 assert(hg_npu_fw_start(&fw)==-EALREADY);
 alter_epoch=1;sent=set_calls;assert(hg_npu_fw_stop_workers(&fw)==-ESTALE&&set_calls==sent);
 alter_epoch=0;read_error=-EIO;assert(hg_npu_fw_stop_workers(&fw)==-EIO);
 read_error=0;no_effect=1;assert(hg_npu_fw_stop_workers(&fw)==-ETIMEDOUT&&hg_gate.run);
 no_effect=0;never_ack=1;sleeps=0;
 assert(hg_npu_fw_stop_workers(&fw)==-ETIMEDOUT&&!hg_gate.run&&hg_retired);
 assert(sleeps==20&&hg_fw_stopped(&hg_gate)!=HG_FW_WORKERS);
 never_ack=0;sleeps=0;assert(!hg_npu_fw_stop_workers(&fw)&&sleeps==3);
 assert(hg_fw_stopped(&hg_gate)==HG_FW_WORKERS);
 assert(hg_npu_fw_start(&fw)==-ESTALE); /* No in-place restart. */
 assert(hg_wifi_mail_pool(pool)==NPU_MBOX_EINVAL);
 struct hg_npu_fw next={0};
 assert(hg_npu_fw_configure(&next,&npu,1)==-ESTALE);
 assert(!hg_npu_fw_configure(&next,&npu,2));
 /* Stale acknowledgements from epoch 1 do not acknowledge epoch 2. */
 assert(!hg_fw_stopped(&hg_gate));
 for(unsigned i=1;i<=3;i++)assert(!hg_fw_checkpoint(&hg_gate,i));
 assert(hg_fw_stopped(&hg_gate)==HG_FW_WORKERS);
 u32 legacy[3]={0,9,1};assert(hg_wifi_legacy_allowed(legacy,12,1));
 legacy[2]=0;assert(!hg_wifi_legacy_allowed(legacy,12,1));
 legacy[1]=4;assert(!hg_wifi_legacy_allowed(legacy,12,1));
 legacy[1]=1;legacy[2]=1536;assert(hg_wifi_legacy_allowed(legacy,12,1));
 legacy[2]=1537;assert(!hg_wifi_legacy_allowed(legacy,12,1));
 legacy[1]=14;legacy[2]=2;assert(hg_wifi_legacy_allowed(legacy,12,1));
 hg_gate.run=1;assert(!hg_wifi_legacy_allowed(legacy,12,1));hg_gate.run=0;
 assert(!hg_wifi_legacy_allowed(legacy,16,1));
 assert(!hg_fw_checkpoint(&hg_gate,0)&&!hg_fw_checkpoint(&hg_gate,4));
 u32 msg[10]={0};assert(hg_wifi_mail_set(msg,12)==NPU_MBOX_EINVAL);
 assert(hg_wifi_mail_get(msg,12)==NPU_MBOX_EINVAL);
 msg[0]=1;assert(hg_wifi_mail_get(msg,40)==NPU_MBOX_EINVAL);
 puts("PASS: actual RV32/host handshake; magic/ABI/model checks, setup rejection, no-op ACKs, missing worker ACKs, timeout, stale epoch and fresh configuration");
}
'''

with tempfile.TemporaryDirectory(prefix='hg-fw-control-') as directory:
    tmp = Path(directory)
    for name in ['hg_npu_fw_abi.h', 'hg_npu_fw.h']:
        text = (host / name).read_text()
        (tmp / name).write_text('\n'.join(line for line in text.splitlines()
                                          if not line.startswith('#include <linux/')))
    (tmp / 'hg_gate.h').write_text((firmware / 'hg_gate.h').read_text())
    def implementation(path):
        return '\n'.join(line for line in path.read_text().splitlines()
                         if not line.startswith('#include '))
    code = stub + '\n#include "hg_gate.h"\n'
    code += implementation(firmware / 'hg_control.c')
    code += '\n#include "hg_npu_fw.h"\n' + transport
    code += implementation(host / 'hg_npu_fw.c') + harness
    (tmp / 'test.c').write_text(code)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra',
                    '-Werror', '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    str(tmp / 'test.c'), '-o', str(tmp / 'test')], check=True)
    subprocess.run([str(tmp / 'test')], check=True,
                   env={**os.environ, 'UBSAN_OPTIONS': 'halt_on_error=1'})
