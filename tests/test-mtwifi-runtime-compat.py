"""Replay driver MAC updates and EAPOL tail bounds against actual Linux helpers.

Usage: python3 tests/test-mtwifi-runtime-compat.py DRIVER_ARCHIVE LINUX_SOURCE
No keys, cryptographic computations, firmware or hardware are involved.
"""
from pathlib import Path
import hashlib
import os
import re
import subprocess
import sys
import tempfile

repo = Path(__file__).resolve().parents[1]
package = repo / 'local_packages/mtkwifi/mtwifi-an7581'
archive, linux = map(Path, sys.argv[1:])
expected = re.search(r'^PKG_HASH:=(\w+)$', (package / 'Makefile').read_text(), re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected


def function(source, name):
    signature = re.search(r'(?:static inline void\s+|void\s+|int\s+|__FORTIFY_INLINE bool\s+)' + name + r'\(', source)
    assert signature, name
    start = signature.start()
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


kernel_mac = '\n'.join([
    function((linux / 'net/core/dev_addr_lists.c').read_text(), 'dev_addr_check'),
    function((linux / 'net/core/dev_addr_lists.c').read_text(), 'dev_addr_mod'),
    function((linux / 'include/linux/netdevice.h').read_text(), '__dev_addr_set'),
    function((linux / 'include/linux/etherdevice.h').read_text(), 'eth_hw_addr_set'),
])
fortify = function((linux / 'include/linux/fortify-string.h').read_text(), 'fortify_memcpy_chk')

stub = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <setjmp.h>
typedef unsigned char UCHAR,u8,*PUCHAR;
typedef size_t __kernel_size_t;
#define IN
#define GNU_PACKED __attribute__((packed))
#define ETH_ALEN 6
#define MAC_ADDR_LEN 6
#define MAX_ADDR_LEN 32
#define TRUE 1
#define FALSE 0
#define OPMODE_STA 1
#define CONFIG_STA_SUPPORT 1
#define CONFIG_WIRELESS_EXT 1
#define WIRELESS_EXT 22
#define KERNEL_VERSION(a,b,c) (((a)<<16)+((b)<<8)+(c))
#define LINUX_VERSION_CODE KERNEL_VERSION(6,18,71)
#define NDIS_STATUS_SUCCESS 0
#define NDIS_STATUS_FAILURE 1
#define HARD_START_XMIT_FUNC void *
#define RT_CONFIG_IF_OPMODE_ON_STA(mode) if ((mode)==OPMODE_STA)
#define MTWF_DBG(...)
#define RT_DEV_PRIV_FLAGS_SET(dev,v) ((dev)->priv_flags=(v))
#define container_of(p,t,m) ((t*)((char*)(p)-offsetof(t,m)))
struct net_device_ops {void *ndo_open,*ndo_stop,*ndo_start_xmit,*ndo_do_ioctl,*ndo_get_stats,*ndo_validate_addr;};
struct netdev_hw_addr {u8 addr[MAX_ADDR_LEN];int node;};
struct net_device {
 const u8 *dev_addr;u8 dev_addr_shadow[MAX_ADDR_LEN];unsigned addr_len;
 struct {int tree;} dev_addrs;struct net_device_ops *netdev_ops;
 void *ethtool_ops,*wireless_handlers;unsigned priv_flags;char name[16];
};
typedef struct net_device *PNET_DEV;
typedef struct {void *open,*stop,*xmit,*ioctl,*get_stats,*iw_handler;
 u8 devAddr[6];unsigned priv_flags;bool needProtcted;} RTMP_OS_NETDEV_OP_HOOK;
static unsigned addr_warnings,erases,inserts,registrations,queue_stops;
static int registration_error,RALINK_Ethtool_Ops,rt28xx_iw_handler_def;
#define netdev_warn(...)
#define netdev_WARN(...) (++addr_warnings)
#define WARN_ON(condition) assert(!(condition))
static void rb_erase(void *node,void *tree) {(void)node;(void)tree;erases++;}
static int __hw_addr_insert(void *tree,struct netdev_hw_addr *ha,unsigned len)
{(void)tree;(void)ha;assert(len==6);inserts++;return 0;}
static void dev_addr_check(struct net_device *dev);
static int register_netdev(struct net_device *dev) {dev_addr_check(dev);registrations=1;return registration_error;}
static int register_netdevice(struct net_device *dev) {dev_addr_check(dev);registrations=2;return registration_error;}
static void netif_stop_queue(struct net_device *dev) {(void)dev;queue_stops++;}
static void os_move_mem(void *dest,const void *src,size_t len) {memmove(dest,src,len);}
static void os_zero_mem(void *dest,size_t len) {memset(dest,0,len);}
#define __FORTIFY_INLINE static inline __attribute__((always_inline))
#define __compiletime_lessthan(a,b) (__builtin_constant_p((a)<(b)) && (a)<(b))
#define IS_ENABLED(x) 0
#define FORTIFY_WRITE 1
#define FORTIFY_READ 2
static jmp_buf overflow;
static void fortify_panic(u8 func,int kind,size_t capacity,size_t length,bool trap)
{(void)func;(void)kind;(void)capacity;(void)length;(void)trap;longjmp(overflow,1);}
#define __write_overflow() abort()
#define __read_overflow2() abort()
#define __write_overflow_field(a,b) do {} while (0)
#define __read_overflow2_field(a,b) do {} while (0)
'''

harness = r'''
__attribute__((noinline)) static bool store_mic(PEAPOL_PACKET p,const u8 *data,size_t len)
{
 bool warning=fortify_memcpy_chk(len,__builtin_dynamic_object_size(p->KeyDesc.KeyMicAndData,0),
  SIZE_MAX,__builtin_dynamic_object_size(p->KeyDesc.KeyMicAndData,1),SIZE_MAX,0);
 memmove(p->KeyDesc.KeyMicAndData,data,len);return warning;
}
__attribute__((noinline)) static bool store_data(PEAPOL_PACKET p,const u8 *data,size_t mic_len,size_t len)
{
 u8 *out=p->KeyDesc.KeyMicAndData+mic_len+2;
 bool warning=fortify_memcpy_chk(len,__builtin_dynamic_object_size(out,0),
  SIZE_MAX,__builtin_dynamic_object_size(out,1),SIZE_MAX,0);
 memmove(out,data,len);return warning;
}
int main(void) {
 struct netdev_hw_addr ha={0};struct net_device_ops ops={0};
 struct net_device dev={.dev_addr=ha.addr,.addr_len=6,.netdev_ops=&ops,.name="ra0"};
 u8 mac[6]={2,1,2,3,4,5};u8 name[16]={0};
 assert(!RtmpOSNetDevAddrSet(OPMODE_STA,&dev,mac,name));
 assert(!strcmp((char*)name,"ra0"));dev_addr_check(&dev);
 assert(!memcmp(dev.dev_addr,mac,6));
 assert(BASELINE ? addr_warnings>0 : addr_warnings==0);
 memset(&ha,0,sizeof(ha));memset(dev.dev_addr_shadow,0,sizeof(dev.dev_addr_shadow));
 RTMP_OS_NETDEV_OP_HOOK hook={.devAddr={2,6,7,8,9,10},.priv_flags=13};
 addr_warnings=0;
 assert(!RtmpOSNetDevAttach(OPMODE_STA,&dev,&hook));
 assert(registrations==1&&queue_stops==1&&dev.priv_flags==13);
 assert(!memcmp(dev.dev_addr,hook.devAddr,6));
 assert(BASELINE ? addr_warnings>0 : addr_warnings==0);
 if (!BASELINE) assert(erases==2&&inserts==2&&!memcmp(dev.dev_addr,dev.dev_addr_shadow,6));
 hook.needProtcted=true;registration_error=-1;
 assert(RtmpOSNetDevAttach(0,&dev,&hook)==NDIS_STATUS_FAILURE&&registrations==2);
 _Static_assert(sizeof(KEY_INFO)==2,"wire key info size");
 _Static_assert(sizeof(KEY_DESCRIPTER)==77,"wire descriptor size");
 _Static_assert(sizeof(EAPOL_PACKET)==81,"wire packet prefix size");
 _Static_assert(offsetof(EAPOL_PACKET,KeyDesc.KeyMicAndData)==81,"wire tail offset");
 u8 *storage=malloc(1532);assert(storage);memset(storage,0xa5,1532);
 PEAPOL_PACKET p=(PEAPOL_PACKET)(storage+16);u8 payload[512];
 for(unsigned i=0;i<512;i++)payload[i]=(u8)(i^0x5a);
 const unsigned mic_sizes[]={16,24},data_sizes[]={56,128,512};
 for(unsigned m=0;m<2;m++)for(unsigned n=0;n<3;n++) {
  memset(storage+16,0,1500);
  assert(store_mic(p,payload,mic_sizes[m])==!!BASELINE);
  assert(store_data(p,payload,mic_sizes[m],data_sizes[n])==!!BASELINE);
  assert(!memcmp(storage+16+81,payload,mic_sizes[m]));
  assert(!memcmp(storage+16+81+mic_sizes[m]+2,payload,data_sizes[n]));
  for(unsigned i=0;i<16;i++)assert(storage[i]==0xa5&&storage[1516+i]==0xa5);
 }
 free(storage);
 /* The actual Linux enclosing-object overflow check remains effective. */
 if (!setjmp(overflow)) {
  volatile size_t len=1501;
  fortify_memcpy_chk(len,1500,SIZE_MAX,SIZE_MAX,SIZE_MAX,0);
  abort();
 }
 puts(BASELINE ? "PASS: original driver reproduces MAC-shadow and FORTIFY member warnings" :
  "PASS: kernel MAC API, unchanged wire layout, flexible-tail copies, guards and retained FORTIFY bounds");
}
'''

with tempfile.TemporaryDirectory(prefix='mtwifi-runtime-compat-') as directory:
    root = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive), '-C', str(root)], check=True)
    old = None
    for patch in sorted((package / 'patches').glob('*.patch')):
        if patch.name.startswith('021-'):
            old = [(root / name).read_text() for name in (
                'mt_wifi/os/linux/rt_linux.c', 'mt_wifi/embedded/include/security/dot11i_wpa.h')]
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=root, check=True, stdout=subprocess.DEVNULL)
    assert old is not None
    new = [(root / name).read_text() for name in (
        'mt_wifi/os/linux/rt_linux.c', 'mt_wifi/embedded/include/security/dot11i_wpa.h')]
    for baseline, (driver, header) in [(1, old), (0, new)]:
        start = header.index('typedef\tstruct GNU_PACKED _KEY_INFO {')
        end = header.index('EAPOL_PACKET, *PEAPOL_PACKET;', start) + len('EAPOL_PACKET, *PEAPOL_PACKET;')
        constants = '\n'.join(line for line in header.splitlines()
                              if re.match(r'#define\s+LEN_KEY_DESC_(?:NONCE|IV|RSC|ID|REPLAY)\s', line))
        # Kernel helpers retain their original signatures.
        macros = stub.replace('static void dev_addr_check(struct net_device *dev);',
                              'void dev_addr_check(struct net_device *dev);')
        code = ('#define BASELINE ' + str(baseline) + '\n' + macros + kernel_mac + '\n' + fortify + '\n' +
                constants + '\n' + header[start:end] + '\n' +
                function(driver, 'RtmpOSNetDevAddrSet') + '\n' +
                function(driver, 'RtmpOSNetDevAttach') + '\n' + harness)
        (root / 'test.c').write_text(code)
        subprocess.run([os.environ.get('CC', 'cc'), '-O2', '-std=gnu11', '-Wall', '-Wextra',
                        '-Wno-unused-parameter', '-Wno-unused-function', '-Wno-discarded-qualifiers',
                        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                        str(root / 'test.c'), '-o', str(root / 'test')], check=True)
        subprocess.run([str(root / 'test')], check=True)
