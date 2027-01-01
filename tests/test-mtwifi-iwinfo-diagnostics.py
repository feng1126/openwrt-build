#!/usr/bin/env python3
"""Run real iwinfo parsers against malformed and versioned driver fixtures."""
from pathlib import Path
import os
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'patches/mtwifi-iwinfo/src'
source = (SRC / 'iwinfo_mtk.c').read_text()


def function(name):
    start = re.search(r'static [^\n]+\b' + name + r'\(', source).start()
    at = source.index('{', start)
    depth, end = 1, at + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


PRE = r'''
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <linux/wireless.h>
#include "mtwifi.h"
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
static int mode, auth=1, pair=1, group=1;
static int mtk_dev2phy(const char *d,char *p,size_t n) {snprintf(p,n,"%s",d);return 0;}
static int mtk_is_ifup(const char *d) {return 1;}
static int mtk_channel2freq(int ch, enum MTK_CH_BAND band)
{return band==MTK_CH_BAND_24G?2407+ch*5:5000+ch*5;}
static int mtk_ioctl(const char *name,int cmd,struct iwreq *w) {
 if (mode==1) return -1;
 if (cmd==SIOCGIWRATE) {w->u.bitrate.value=(int32_t)2401000000u;return 0;}
 if (w->u.data.flags==HG_OID_RADIO_INFO) {
  struct hg_radio_info *r=w->u.data.pointer;
  assert(r->size==sizeof(*r)&&r->version==1);
  r->auth_mode=auth;r->pair_cipher=pair;r->group_cipher=group;
  r->channel=11;r->center1=9;r->center2=0;
  if(mode==2)r->version=2;
  if(mode==3)w->u.data.length--;
 } else {
  struct hg_sta_info *s=w->u.data.pointer;
  assert(s->size==64&&s->version==1);
  s->authorized=1;s->authenticated=1;
  s->flags=HG_STA_COUNTERS|HG_STA_RX_PHY|HG_STA_WME;
  s->rx_bytes_lo=12;s->rx_bytes_hi=1;s->tx_bytes_lo=99;s->tx_bytes_hi=2;
  s->rx_packets=123;s->tx_packets=456;s->tx_failed=7;s->tx_retries=8;s->inactive_ms=5000;
  s->rx_phy=(8u<<16)|(2u<<14)|(11u<<8)|1u;
  if(mode==2)s->version=2;
  if(mode==3)w->u.data.length--;
  if(mode==4)s->mac[0]^=0xff;
  if(mode==5)s->authorized=2;
 }
 return 0;
}
'''
POST = r'''
static void fixture(char *out,int total,int index,const char *ssid,int quality,int slen) {
 sprintf(out,"\nTotal=%-4d\n%-4s%-4s%-33s%-20s%-23s%-8s%-9s%-11s%-7s%-3s%-8s\n"
 "%-4d%-4d%-33s%-20s%-23s%-8d%-9d%-11s%-7s%-3s%-8d\n",total,
 "No","Ch","SSID","BSSID","Security","Rssi","Siganl(%)","W-Mode"," ExtCH","NT","SSID_Len",
 index,11,ssid,"6a:80:c8:4d:6e:0b","WPA2PSK/AES",-75,quality,"11ax","NONE","In",slen);
}
int main(void) {
 int n,value,next,total;
 struct hg_radio_info radio;
 struct iwinfo_crypto_entry crypt;
 struct iwinfo_rate_entry rate={0};
 assert(sizeof(struct hg_radio_info)==32&&sizeof(struct hg_sta_info)==64);
 assert(!mtk_get_bitrate("rai0",&value)&&value==2401000);
 assert(!mtk_get_center_chan1("ra0",&value)&&value==9);
 assert(!mtk_get_center_chan2("ra0",&value)&&value==0);
 memset(&crypt,0xa5,sizeof(crypt));assert(!mtk_get_encryption("ra0",(char*)&crypt));assert(!crypt.enabled);
 auth=(1u<<SEC_AKM_WPA2PSK)|(1u<<SEC_AKM_SAE_SHA256);
 pair=1u<<SEC_CIPHER_CCMP128;group=1u<<SEC_CIPHER_TKIP;
 assert(!mtk_get_encryption("ra0",(char*)&crypt)&&crypt.wpa_version==6);
 assert(crypt.auth_suites==(IWINFO_KMGMT_PSK|IWINFO_KMGMT_SAE));
 assert(crypt.pair_ciphers==IWINFO_CIPHER_CCMP&&crypt.group_ciphers==IWINFO_CIPHER_TKIP);
 auth=1u<<SEC_AKM_OWE;assert(!mtk_get_encryption("ra0",(char*)&crypt));
 assert(crypt.auth_suites==IWINFO_KMGMT_OWE&&crypt.wpa_version==4);
 auth=1u<<SEC_AKM_FT_SAE_SHA256;assert(!mtk_get_encryption("ra0",(char*)&crypt));
 assert(crypt.auth_suites==IWINFO_KMGMT_SAE&&crypt.wpa_version==4);
 for(mode=1;mode<=3;mode++)assert(mtk_get_radio_info("ra0",&radio)<0);
 mode=0;
 assert(!mtk_decode_rx_phy((8u<<16)|(2u<<14)|(11u<<8)|1u,&rate));
 assert(rate.is_he&&rate.mcs==11&&rate.nss==2&&rate.mhz==20&&rate.he_gi==2&&rate.rate>0);
 assert(!mtk_decode_rx_phy((8u<<16)|(0u<<8)|(1u<<4)|1u,&rate)&&rate.nss==1);
 assert(!mtk_decode_rx_phy(2u<<8,&rate)&&rate.rate==5500);
 const uint32_t bad[]={12u<<16,(8u<<16)|(4u<<5),(8u<<16)|(12u<<8),(8u<<16)|(1u<<4),(4u<<16)|(17u<<8)};
 for(unsigned i=0;i<ARRAY_SIZE(bad);i++)assert(mtk_decode_rx_phy(bad[i],&rate)<0);
 for(mode=0;mode<=5;mode++) {
  struct iwinfo_assoclist_entry e={.mac={0x6a,0x80,0xc8,0x4d,0x6e,0x0b}};
  int rc=mtk_update_sta_info("ra0",&e);
  if(mode)assert(rc<0&&!e.rx_bytes&&!e.is_authorized);
  else {
   assert(!rc&&e.is_authorized&&e.is_authenticated&&e.is_wme);
   assert(e.rx_bytes==4294967308ULL&&e.tx_bytes==8589934691ULL);
   assert(e.rx_packets==123&&e.tx_packets==456&&e.tx_failed==7&&e.tx_retries==8);
   assert(e.inactive==5000&&e.rx_rate.is_he&&e.rx_rate.he_gi==2);
  }
 }
 mode=0;
 char *data=malloc(200000),*copy=malloc(200000);
 union {max_align_t align;unsigned char data[IWINFO_BUFSIZE+64];} output;
 char *buf=(char*)output.data;
 fixture(data,1,0,"OPEN in SSID",80,12);
 n=next=0;assert(!mtk_parse_scan_page(data,buf,&n,&next,&total,MTK_CH_BAND_24G));
 struct iwinfo_scanlist_entry *scan=(void*)buf;
 assert(next==1&&n==sizeof(*scan)&&scan->mhz==2462&&scan->band==IWINFO_BAND_24);
 assert((int8_t)scan->signal==-75&&scan->quality==80&&scan->crypto.enabled);
 assert(scan->crypto.auth_suites==IWINFO_KMGMT_PSK&&scan->crypto.pair_ciphers==IWINFO_CIPHER_CCMP);
 for(unsigned i=0;i<sizeof(scan->reserved);i++)assert(!scan->reserved[i]);
 const char *empty[]={"No BssInfo\n","\nTotal=0\n"};
 for(unsigned i=0;i<ARRAY_SIZE(empty);i++){strcpy(data,empty[i]);n=next=0;assert(!mtk_parse_scan_page(data,buf,&n,&next,&total,MTK_CH_BAND_24G)&&!n);}
 const char *malformed[]={"","Total=-1\n","Total=999999999999999999\n","Total=2\n","Total=1\nwrong columns\n"};
 for(unsigned i=0;i<ARRAY_SIZE(malformed);i++){strcpy(data,malformed[i]);n=next=0;assert(mtk_parse_scan_page(data,buf,&n,&next,&total,MTK_CH_BAND_24G)<0);}
 fixture(data,1,0,"test",101,4);n=next=0;assert(mtk_parse_scan_page(data,buf,&n,&next,&total,MTK_CH_BAND_24G)<0);
 fixture(data,1,0,"test",80,33);n=next=0;assert(mtk_parse_scan_page(data,buf,&n,&next,&total,MTK_CH_BAND_24G)<0);
 fixture(data,1,0,"test",80,4);size_t size=strlen(data);strcpy(copy,data);
 for(size_t cut=0;cut<=size;cut++) {char *shortbuf=malloc(cut+1);memcpy(shortbuf,copy,cut);shortbuf[cut]=0;n=next=0;mtk_parse_scan_page(shortbuf,buf,&n,&next,&total,MTK_CH_BAND_24G);free(shortbuf);}
 fixture(data,2000,0,"test",80,4);char *row=strrchr(data,'\n');*row=0;row=strrchr(data,'\n')+1;
 char rowcopy[512];snprintf(rowcopy,sizeof(rowcopy),"%s\n",row);*row=0;
 for(int i=0;i<1000;i++){char head[16];snprintf(head,sizeof(head),"%-4d",i);memcpy(rowcopy,head,4);strcat(data,rowcopy);}
 memset(buf,0xa5,sizeof(output.data));n=next=0;
 assert(!mtk_parse_scan_page(data,buf,&n,&next,&total,MTK_CH_BAND_24G)&&n<=IWINFO_BUFSIZE&&next==total);
 for(unsigned i=IWINFO_BUFSIZE;i<sizeof(output.data);i++)assert(output.data[i]==0xa5);
 n=123;assert(mtk_get_survey("ra0",buf,&n)<0&&!n);
 free(data);free(copy);
 puts("PASS: bitrate overflow, security bitmaps, versioned ABI, RX metadata, counters, scan truncation/capacity, survey");
}
'''
with tempfile.TemporaryDirectory(prefix='mtwifi-diagnostics-') as directory:
    tmp = Path(directory)
    (tmp / 'iwinfo.h').write_text((ROOT / 'tests/mtwifi-iwinfo-test.h').read_text())
    for name in ['mtwifi.h', 'mtwifi_hg_abi.h', 'iwinfo_mtk_rate.c']:
        (tmp / name).write_text((SRC / name).read_text())
    names = ['mtk_get_bitrate', 'mtk_get_radio_info', 'mtk_get_center_chan1',
             'mtk_get_center_chan2', 'fill_rate_info', 'mtk_decode_rx_phy',
             'mtk_update_sta_info', 'mtk_cipher_mask', 'mtk_get_encryption',
             'mtk_scan_number', 'mtk_parse_scan_page', 'mtk_get_survey']
    enum = source[source.index('enum {\n\tSCAN_DATA_CH'):source.index('static int mtk_scan_number')]
    test = tmp / 'test.c'
    test.write_text(PRE + '\n#include "iwinfo_mtk_rate.c"\n' + enum + '\n' +
                    '\n'.join(function(name) for name in names) + POST)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-O1', '-g', '-Wall',
                    '-Wno-unused-parameter', '-Wno-sign-compare',
                    '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                    '-I', str(tmp), str(test), '-o', str(tmp / 'test')], check=True)
    subprocess.run([str(tmp / 'test')], check=True)
