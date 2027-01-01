#!/usr/bin/env python3
"""Compile the real list readers against deterministic vendor ioctl fixtures."""
from pathlib import Path
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'patches/mtwifi-iwinfo/src'


def function(source, name):
    start = source.index('static int ' + name + '(')
    opening = source.index('{', start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


HEADER = r'''
#include <stdint.h>
#define IWINFO_BUFSIZE (24 * 1024)
#define IWINFO_BAND_24 1
#define IWINFO_BAND_5 2
#define IWINFO_BAND_6 4
struct iwinfo_hardware_id;
struct iwinfo_rate_entry { unsigned rate, reserved[8]; };
struct iwinfo_assoclist_entry {
 uint8_t mac[6]; int8_t signal, signal_avg;
 unsigned connected_time;
 struct iwinfo_rate_entry rx_rate, tx_rate;
 unsigned reserved[20];
};
struct iwinfo_freqlist_entry {
 uint8_t band, channel; uint32_t mhz; uint8_t restricted; uint32_t flags;
};
'''
PREAMBLE = r'''
#include <assert.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <linux/wireless.h>
#include "mtwifi.h"
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
static int selected_band, failure, malformed, clients = 2, rx_query, rx_calls, cached_rx;
static int mtk_dev2phy(const char *d, char *out, size_t n)
{ snprintf(out, n, "%s", d); return failure == 1 ? -1 : 0; }
static int mtk_is_ifup(const char *d) { return 1; }
static int mtk_get_band(const char *d) { return selected_band; }
static int mtk_channel2freq(int ch, enum MTK_CH_BAND band)
{ return band == MTK_CH_BAND_24G ? 2407 + ch * 5 : 5000 + ch * 5; }
static int mtk_update_sta_info(const char *d, struct iwinfo_assoclist_entry *e)
{ return -1; }
static void mtk_parse_rateinfo(RT_802_11_MAC_ENTRY *p,
 struct iwinfo_rate_entry *rx, struct iwinfo_rate_entry *tx)
{ tx->rate = p->TxRate.word; rx->rate = p->LastRxRate; }
static int mtk_ioctl(const char *d, int cmd, struct iwreq *w)
{
 if (failure == 2) return -1;
 if (cmd == RT_PRIV_IOCTL && w->u.data.flags == OID_802_11_STA_RATES) {
  rx_calls++;
  if (!rx_query || rx_query == 2) return -1;
  unsigned char *raw = w->u.data.pointer;
  uint32_t value = rx_query == 6 ? UINT32_MAX : rx_query == 7 ? 0 : 68 + raw[5];
  memcpy(raw + 12, &value, 4); /* RX Mbps follows the TX Mbps word. */
  raw[32] = rx_query != 3;
  if (rx_query == 4) w->u.data.length--;
  if (rx_query == 5) raw[5] ^= 0xff;
 } else if (cmd == RTPRIV_IOCTL_GET_MAC_TABLE_STRUCT) {
  /* Serialize independently by the driver's documented offsets/40-byte stride. */
  unsigned char *raw = w->u.data.pointer;
  unsigned long count = malformed == 1 ? 545 : clients;
  memcpy(raw, &count, sizeof(count));
  for (unsigned i = 0; i < clients && i < 544; i++) {
   unsigned char *p = raw + sizeof(unsigned long) + 40 * i;
   const unsigned char mac[6] = {0x6a,0x80,0xc8,0x4d,0x6e,(unsigned char)i};
   uint32_t connected = 100 + i, tx = 0xa051 + i;
   memcpy(p + 1, mac, 6);
   p[12] = -81; p[13] = -75 - (i % 5); p[14] = 0; p[15] = -127;
   memcpy(p + 16, &connected, 4); memcpy(p + 20, &tx, 4);
   if (cached_rx) memcpy(p + 24, &cached_rx, 4);
  }
  w->u.data.length = malformed == 2 ? sizeof(unsigned long) : 21768;
 } else {
  struct channel_list_basic *p = w->u.data.pointer;
  p->ChListNum = malformed == 1 ? 60 : 2;
  p->ChList[0].channel = selected_band == MTK_CH_BAND_24G ? 1 : 36;
  p->ChList[1].channel = selected_band == MTK_CH_BAND_24G ? 11 : 149;
  w->u.data.length = malformed == 2 ? 1 : sizeof(*p);
 }
 return 0;
}
'''
MAIN = r'''
int main(void)
{
 union { max_align_t align; unsigned char buf[IWINFO_BUFSIZE + 64]; } storage;
 char *buf = (char *)storage.buf;
 const int initial[] = {0, -1, 123456};
 int len;
 assert(sizeof(RT_802_11_MAC_ENTRY) == 40);
 assert(sizeof(HTTRANSMIT_SETTING) == 2);
 HTTRANSMIT_SETTING rate = { .word = 0xa051 };
 assert(rate.field.MODE == MODE_HE && rate.field.MCS == 17);
 assert(rate.field.BW == BW_20 && rate.field.ShortGI == 0);
 assert(offsetof(RT_802_11_MAC_ENTRY, LastRxRate) == 24);
 assert(offsetof(RT_802_11_MAC_ENTRY, ConnectedTime) == 16);
 assert(offsetof(RT_802_11_MAC_ENTRY, TxRate) == 20);
 for (unsigned j = 0; j < ARRAY_SIZE(initial); j++) {
  memset(buf, 0xa5, sizeof(storage.buf)); len = initial[j];
  assert(mtk_get_assoclist("ra0", buf, &len) == 0);
  assert(len == 2 * sizeof(struct iwinfo_assoclist_entry));
  struct iwinfo_assoclist_entry *a = (void *)buf;
  for (unsigned i = 0; i < 2; i++) {
   assert(a[i].mac[5] == i && a[i].signal == -75 - i);
   assert(a[i].signal_avg == a[i].signal && a[i].connected_time == 100 + i);
   assert(a[i].tx_rate.rate == 0xa051 + i && a[i].rx_rate.rate == 0);
   for (unsigned k = 0; k < ARRAY_SIZE(a[i].reserved); k++) assert(!a[i].reserved[k]);
  }
  for (unsigned band = 0; band < 2; band++) {
   selected_band = band ? MTK_CH_BAND_5G : MTK_CH_BAND_24G;
   len = initial[j]; memset(buf, 0xa5, sizeof(storage.buf));
   assert(mtk_get_freqlist("ra0", buf, &len) == 0);
   assert(len == 2 * sizeof(struct iwinfo_freqlist_entry));
   struct iwinfo_freqlist_entry *f = (void *)buf;
   assert(f[0].band == (band ? IWINFO_BAND_5 : IWINFO_BAND_24));
   assert(f[0].mhz == (band ? 5180 : 2412));
   assert(!f[0].flags && !f[1].flags && !f[0].restricted);
  }
 }
 for (malformed = 1; malformed <= 2; malformed++) {
  len = 0; assert(mtk_get_assoclist("ra0", buf, &len) < 0 && !len);
  len = 0; assert(mtk_get_freqlist("ra0", buf, &len) < 0 && !len);
 }
 malformed = 0;
 for (failure = 1; failure <= 2; failure++) {
  len = 999; assert(mtk_get_assoclist("ra0", buf, &len) < 0 && !len);
  len = 999; assert(mtk_get_freqlist("ra0", buf, &len) < 0 && !len);
 }
 failure = 0; clients = 0; len = 999;
 assert(mtk_get_assoclist("ra0", buf, &len) == 0 && !len);
 clients = 544; memset(buf, 0xa5, sizeof(storage.buf)); len = 0;
 assert(mtk_get_assoclist("ra0", buf, &len) == 0);
 assert(len <= IWINFO_BUFSIZE && len > 0);
 for (unsigned i = IWINFO_BUFSIZE; i < sizeof(storage.buf); i++)
  assert(storage.buf[i] == 0xa5);
 clients = 2; malformed = failure = 0;
 for (rx_query = 1; rx_query <= 7; rx_query++) {
  rx_calls = 0; len = 0; memset(buf, 0xa5, sizeof(storage.buf));
  assert(mtk_get_assoclist("ra0", buf, &len) == 0);
  assert(rx_calls == 2 && len == 2 * sizeof(struct iwinfo_assoclist_entry));
  struct iwinfo_assoclist_entry *a = (void *)buf;
  for (unsigned i = 0; i < 2; i++) {
   assert(a[i].rx_rate.rate == (rx_query == 1 ? (68 + i) * 1000 : 0));
   assert(a[i].signal == -75 - i); /* RX errors must not hide the client. */
  }
 }
 cached_rx = 12345; rx_calls = 0; len = 0;
 assert(mtk_get_assoclist("ra0", buf, &len) == 0 && !rx_calls);
 assert(((struct iwinfo_assoclist_entry *)buf)[0].rx_rate.rate == 12345);
 puts("MTK iwinfo list and firmware RX rate regression checks passed");
}
'''

with tempfile.TemporaryDirectory(prefix='mtwifi-iwinfo-') as directory:
    tmp = Path(directory)
    (tmp / 'iwinfo.h').write_text(HEADER)
    # Use the actual ABI header, with a minimal iwinfo surface for these readers.
    (tmp / 'mtwifi.h').write_text((SRC / 'mtwifi.h').read_text())
    (tmp / 'mtwifi_hg_abi.h').write_text((SRC / 'mtwifi_hg_abi.h').read_text())
    source = (SRC / 'iwinfo_mtk.c').read_text()
    test = tmp / 'test.c'
    test.write_text(PREAMBLE + '\n' + function(source, 'mtk_get_rx_rate') +
                    '\n' + function(source, 'mtk_get_assoclist') +
                    '\n' + function(source, 'mtk_get_freqlist') + MAIN)
    subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall',
                    '-Wno-unused-parameter', '-Wno-sign-compare',
                    '-fsanitize=undefined', '-fno-sanitize-recover=all',
                    '-o', str(tmp / 'test'), str(test)], check=True)
    subprocess.run([str(tmp / 'test')], check=True)
