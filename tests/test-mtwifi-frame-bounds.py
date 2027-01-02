"""Exercise actual frame-copy preambles and control handlers with bounded buffers."""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
package = repo / 'local_packages/mtkwifi/mtwifi-an7581'
archive = Path(sys.argv[1])
assert hashlib.sha256(archive.read_bytes()).hexdigest() == re.search(
    r'^PKG_HASH:=(\w+)$', (package / 'Makefile').read_text(), re.M)[1]


def function(source, name):
    start = source.index('VOID ' + name + '(')
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


stub = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
typedef unsigned char UCHAR,UINT8,*PUCHAR;
typedef unsigned short USHORT;
typedef unsigned UINT,UINT32;
typedef unsigned long ULONG;
#define VOID void
#define IN
#define OUT
#define GNU_PACKED __attribute__((packed))
#define DOT11_N_SUPPORT 1
#define MAC_ADDR_LEN 6
#define FALSE 0
#define END_OF_ARGS -1
#define CONV_ARRARY_TO_UINT16(p) (((unsigned)(p)[0]<<8)|(p)[1])
#define NdisZeroMemory(p,n) memset(p,0,n)
static void debug(const char *fmt,...) {(void)fmt;}
#define MTWF_DBG(ad,cat,sub,lvl,fmt,...) debug(fmt,##__VA_ARGS__)
#define MACSTR "%02x:%02x:%02x:%02x:%02x:%02x"
#define MAC2STR(p) (p)[0],(p)[1],(p)[2],(p)[3],(p)[4],(p)[5]
typedef struct GNU_PACKED {UCHAR version:2,type:2,SubType:4;UCHAR flags;} FRAME_CONTROL;
typedef struct GNU_PACKED {USHORT ACKPolicy:1,MTID:1,Compressed:1,reserved:9,TID:4;} BAR_CONTROL,BA_CONTROL;
typedef union {USHORT word;struct {USHORT FragNum:4,StartSeq:12;} field;} BASEQ_CONTROL;
typedef struct {int dummy;} RTMP_ADAPTER;
typedef void *PNDIS_PACKET;
typedef struct {void *FC,*pRxPacket;unsigned DataSize,MPDUtotalByteCnt,wcid;UCHAR Addr1[6],Addr2[6];} RX_BLK;
#define SUBTYPE_BLOCK_ACK_REQ 8
#define SUBTYPE_BLOCK_ACK 9
#define SUBTYPE_TRIGGER 2
#define SUBTYPE_ACK 13
#define NDIS_STATUS_SUCCESS 0
#define NDIS_STATUS_FAILURE 1
static unsigned released,release_status,bars,teardowns;
#define RELEASE_NDIS_PACKET(ad,p,s) do {released++;release_status=(s);free(p);} while(0)
static void bar_process(RTMP_ADAPTER *ad,unsigned wcid,unsigned len,void *p)
{(void)ad;(void)wcid;assert(len>=20);bars++;volatile unsigned char seq=((unsigned char*)p)[19];(void)seq;}
static void ba_rec_session_tear_down(RTMP_ADAPTER *ad,unsigned wcid,unsigned tid,bool passive)
{(void)ad;(void)wcid;(void)tid;(void)passive;teardowns++;}
static size_t allocation_size;
static unsigned allocations,copies,violations,fail_alloc;
static unsigned char *allocation;
static void os_alloc_mem(void *ad,PUCHAR *out,size_t len)
{
 (void)ad;allocations++;allocation_size=len;
 if(fail_alloc){*out=NULL;return;}
 allocation=malloc(len+32);assert(allocation);memset(allocation,0xa5,len+32);*out=allocation+16;
}
static void os_free_mem(void *out)
{
 assert(out==allocation+16);
 for(unsigned i=0;i<16;i++)assert(allocation[i]==0xa5&&allocation[16+allocation_size+i]==0xa5);
 free(allocation);allocation=NULL;
}
static void MakeOutgoingFrame(unsigned char *out,ULONG *total,UINT len,const void *source,int end)
{
 assert(end==-1);copies++;*total=len;
 if(len>allocation_size){violations++;return;} /* Detect the old unsafe allocation contract without writing out of bounds. */
 memcpy(out,source,len);assert(!memcmp(out,source,len));
}
'''

harness = r'''
static void control(unsigned subtype,unsigned length) {
 unsigned char *frame=calloc(1,length?length:1);assert(frame);
 if(length)frame[0]=(unsigned char)((subtype<<4)|4);
 if(subtype==SUBTYPE_BLOCK_ACK && length>=18)frame[16]=4; /* Compressed BA. */
 RX_BLK rx={.FC=frame,.pRxPacket=frame,.DataSize=length,.MPDUtotalByteCnt=length};
 RTMP_ADAPTER ad={0};unsigned before=released;
 dev_rx_ctrl_frm(&ad,&rx);assert(released==before+1);
}
int main(void) {
 _Static_assert(sizeof(FRAME_BA_REQ)==20,"BAR minimum");
 _Static_assert(sizeof(FRAME_MTBA)==28,"compressed BA minimum");
 for(unsigned n=0;n<20;n++){control(SUBTYPE_BLOCK_ACK_REQ,n);assert(release_status==NDIS_STATUS_FAILURE&&!bars);}
 control(SUBTYPE_BLOCK_ACK_REQ,20);assert(release_status==NDIS_STATUS_SUCCESS&&bars==1&&teardowns==1);
 for(unsigned n=0;n<28;n++){control(SUBTYPE_BLOCK_ACK,n);assert(release_status==NDIS_STATUS_FAILURE);}
 control(SUBTYPE_BLOCK_ACK,28);assert(release_status==NDIS_STATUS_SUCCESS);
 unsigned char *packet=calloc(1,TX_EAPOL_BUFFER);assert(packet);
 PEAPOL_PACKET p=(PEAPOL_PACKET)packet;
 const unsigned lengths[]={99,512,513,1500};
 for(unsigned i=0;i<4;i++) {
  unsigned len=lengths[i]-4;p->Body_Len[0]=len>>8;p->Body_Len[1]=len;
  allocations=copies=violations=0;
  WPACalculateMIC(0,0,NULL,0,p);
  assert(allocations==1&&copies==1&&!allocation);
  assert(BASELINE ? allocation_size==512 : allocation_size==lengths[i]);
  assert(violations==(BASELINE&&lengths[i]>512));
 }
 if(!BASELINE) {
  const unsigned bad[]={0,76,1497,65535};
  for(unsigned i=0;i<4;i++) {
   p->Body_Len[0]=bad[i]>>8;p->Body_Len[1]=bad[i];allocations=copies=0;
   WPACalculateMIC(0,0,NULL,0,p);assert(!allocations&&!copies);
  }
  allocations=0;WPACalculateMIC(0,0,NULL,0,NULL);assert(!allocations);
 }
 p->Body_Len[0]=0;p->Body_Len[1]=95;fail_alloc=1;allocations=copies=0;
 WPACalculateMIC(0,0,NULL,0,p);assert(allocations==1&&!copies);
 free(packet);
 puts(BASELINE ? "PASS: old 512-byte scratch allocation mismatch reproduced without unsafe writes" :
  "PASS: exact frame scratch sizing, invalid length/OOM guards, short BAR/BA rejection and valid control frames");
}
'''

with tempfile.TemporaryDirectory(prefix='mtwifi-frame-bounds-') as directory:
    root = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(root)], check=True)
    old = None
    for patch in sorted((package / 'patches').glob('*.patch')):
        if patch.name.startswith('023-'):
            old = (root / 'mt_wifi/embedded/security/cmm_wpa.c').read_text()
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=root, check=True, stdout=subprocess.DEVNULL)
    assert old is not None
    new = (root / 'mt_wifi/embedded/security/cmm_wpa.c').read_text()
    header = (root / 'mt_wifi/embedded/include/security/dot11i_wpa.h').read_text()
    start = header.index('typedef\tstruct GNU_PACKED _KEY_INFO {')
    end = header.index('EAPOL_PACKET, *PEAPOL_PACKET;', start) + len('EAPOL_PACKET, *PEAPOL_PACKET;')
    packet_layout = header[start:end]
    constants = '\n'.join(line for line in header.splitlines()
                          if re.match(r'#define\s+LEN_KEY_DESC_(?:NONCE|IV|RSC|ID|REPLAY|MIC|MIC_MAX|MIC_SHA384)\s', line))
    capacity = re.search(r'^#define\s+TX_EAPOL_BUFFER\s+\d+',
                         (root / 'mt_wifi/embedded/include/security/wpa_cmm.h').read_text(), re.M)[0]
    mlme = (root / 'mt_wifi/embedded/include/mlme.h').read_text()
    structs = ''
    for name in ('FRAME_BA_REQ', 'FRAME_MTBA'):
        begin = mlme.index('typedef struct GNU_PACKED _' + name + ' {')
        end = mlme.index('*P' + name + ';', begin) + len('*P' + name + ';')
        structs += mlme[begin:end] + '\n'
    controls = function((root / 'mt_wifi/embedded/common/cmm_data.c').read_text(), 'dev_rx_ctrl_frm')
    for baseline, source in ((1, old), (0, new)):
        # Only allocation/frame-copy preamble is exercised. Cryptographic
        # algorithms and MIC generation are outside this memory-bound test.
        preamble = function(source, 'WPACalculateMIC').split('\t/* Calculate MIC*/', 1)[0]
        preamble += '\tos_free_mem(OutBuffer);\n}\n'
        code = ('#define BASELINE ' + str(baseline) + '\n' + stub + '\n' + constants + '\n' +
                capacity + '\n' + packet_layout + '\n' + structs + controls + '\n' + preamble + harness)
        (root / 'test.c').write_text(code)
        subprocess.run([os.environ.get('CC', 'cc'), '-O2', '-std=gnu11', '-Wall', '-Wextra',
                        '-Wno-unused-parameter', '-Wno-unused-variable', '-Wno-unused-but-set-variable',
                        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                        str(root / 'test.c'), '-o', str(root / 'test')], check=True)
        subprocess.run([str(root / 'test')], check=True)
