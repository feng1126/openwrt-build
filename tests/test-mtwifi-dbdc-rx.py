"""Exercise actual vendor RX selection/channel code before and after our patch.

Usage: python3 tests/test-mtwifi-dbdc-rx.py /path/to/mt79xx_20250408-705eb4.tar.xz
The archive stays local; its checksum must match the pinned package source.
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
required = {
    '004-mtwifi-use-complete-wext-definitions.patch',
    '005-mtwifi-dbdc-5g-first-2g-channel.patch',
    '006-mtwifi-bound-text-mac-table-ioctl.patch',
    '007-mtwifi-expose-channel-list.patch',
    '008-mtwifi-dbdc-rx-management.patch',
}
assert required <= {p.name for p in (package / 'patches').glob('*.patch')}, 'missing original trial fixes'
archive = Path(sys.argv[1])
expected = re.search(r'^PKG_HASH:=(\w+)$', (package / 'Makefile').read_text(), re.M)[1]
assert hashlib.sha256(archive.read_bytes()).hexdigest() == expected, 'source hash mismatch'
paths = ['mt_wifi/embedded/ap/ap_data.c', 'mt_wifi/embedded/common/mlme.c']


def fragments(ap, mlme):
    start = ap.index('\t{\n\t\tstruct wifi_dev *recv_wdev', ap.index('/* Signal in MLME_QUEUE'))
    stop = ap.index('\n#ifdef CONFIG_6G_SUPPORT', start)
    selection = ap[start:stop] + '\n*selected = recv_wdev; return TRUE;\n}\n'
    start = mlme.index('BOOLEAN MlmeEnqueueForRecv(')
    stop = mlme.index('\n#ifdef WSC_INCLUDED', start)
    fn = mlme[start:stop]
    # Compile the actual receive-channel expression and actual enqueue statement.
    match = re.search(r'^\s*recv_channel = (.*);$', fn, re.M)
    queued = re.search(r'^\s*Queue->Entry\[Tail\].Channel = (.*);$', fn, re.M)[1]
    channel = ('UCHAR recv_channel = ' + match[1] + ';\n' if match else '')
    channel += 'Queue->Entry[Tail].Channel = ' + queued + ';\n'
    return selection, channel, fn


harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#define TRUE true
#define FALSE false
#define DBDC_BAND0 0
#define MAIN_MBSSID 0
typedef unsigned char UCHAR;
struct wifi_dev {
    unsigned band, channel;
    bool if_up_down_state;
    struct { bool WdevActive; } DevInfo;
};
struct mbss { struct wifi_dev wdev; };
typedef struct {
    struct { bool dbdc_mode; } CommonCfg;
    struct { unsigned BssidNum, BssidNumPerBand[2]; struct mbss MBSSID[6]; } ApCfg;
    struct wifi_dev *wdev_list[6];
    struct { unsigned Channel; } LatchRfRegs;
} RTMP_ADAPTER;
struct peer { struct wifi_dev *wdev; bool none; };
struct rx { unsigned band; };
#define IS_ENTRY_NONE(p) ((p)->none)
static unsigned HcGetBandByWdev(struct wifi_dev *w) { return w->band; }
static bool select_rx(RTMP_ADAPTER *pAd, struct peer *pEntry, struct rx *pRxBlk,
                      struct wifi_dev **selected)
{
SELECTION
}
static unsigned channel_rx(RTMP_ADAPTER *pAd, struct wifi_dev *wdev, UCHAR channel)
{
    struct { UCHAR Channel; } info = {channel}, *rssi_info = &info;
    struct { struct { UCHAR Channel; } Entry[1]; } queue = {0}, *Queue = &queue;
    unsigned Tail = 0;
    (void)pAd; (void)wdev;
CHANNEL
    return Queue->Entry[Tail].Channel;
}
static void init(RTMP_ADAPTER *ad, bool reversed) {
    *ad = (RTMP_ADAPTER){0};
    ad->CommonCfg.dbdc_mode = true;
    ad->ApCfg.BssidNum = 2;
    ad->ApCfg.BssidNumPerBand[0] = 1;
    for (unsigned i = 0; i < 2; i++) {
        struct wifi_dev *w = &ad->ApCfg.MBSSID[i].wdev;
        w->band = reversed ? 1 - i : i;
        w->channel = w->band ? 36 : 1;
        w->if_up_down_state = w->DevInfo.WdevActive = true;
        ad->wdev_list[i] = w;
    }
    ad->LatchRfRegs.Channel = 36;
}
int main(int argc, char **argv) {
    int mode = argc > 1 ? atoi(argv[1]) : 0;
    RTMP_ADAPTER ad;
    struct wifi_dev *chosen = NULL;
    struct rx rx = {0};
    init(&ad, mode == 1);
    if (mode == 2) {
        /* Simultaneous radios leave the global latch on the other band. */
        return channel_rx(&ad, ad.wdev_list[0], 0) == 1 ? 0 : 77;
    }
    if (mode == 1) {
        /* The deployed HG build uses DEFAULT_5G_PROFILE. */
        if (!select_rx(&ad, NULL, &rx, &chosen) || chosen->band != 0) return 77;
        rx.band = 1;
        return select_rx(&ad, NULL, &rx, &chosen) && chosen->band == 1 ? 0 : 77;
    }
    for (unsigned reversed = 0; reversed < 2; reversed++) {
        init(&ad, reversed);
        for (rx.band = 0; rx.band < 2; rx.band++) {
            assert(select_rx(&ad, NULL, &rx, &chosen));
            assert(chosen->band == rx.band);
            struct wifi_dev sta = {.band = rx.band, .channel = rx.band ? 36 : 1};
            struct peer peer = {.wdev = &sta};
            assert(select_rx(&ad, &peer, &rx, &chosen) && chosen == &sta);
            peer.none = true;
            assert(select_rx(&ad, &peer, &rx, &chosen) && chosen != &sta);
            peer.none = false; sta.band = 1 - rx.band;
            assert(select_rx(&ad, &peer, &rx, &chosen) && chosen->band == rx.band);
        }
    }
    init(&ad, true);
    ad.ApCfg.BssidNum = 4;
    ad.ApCfg.MBSSID[1].wdev.DevInfo.WdevActive = false;
    ad.ApCfg.MBSSID[2].wdev = (struct wifi_dev){.band = 0};
    ad.ApCfg.MBSSID[3].wdev = (struct wifi_dev){.band = 0, .if_up_down_state = true,
                                                       .DevInfo.WdevActive = true};
    rx.band = 0;
    assert(select_rx(&ad, NULL, &rx, &chosen) && chosen == &ad.ApCfg.MBSSID[3].wdev);
    ad.ApCfg.MBSSID[3].wdev.if_up_down_state = false;
    assert(select_rx(&ad, NULL, &rx, &chosen) && chosen == &ad.ApCfg.MBSSID[1].wdev);
    rx.band = 2;
    assert(!select_rx(&ad, NULL, &rx, &chosen));
    ad.CommonCfg.dbdc_mode = false;
    assert(select_rx(&ad, NULL, &rx, &chosen) && chosen == ad.wdev_list[0]);
    init(&ad, false);
    assert(channel_rx(&ad, ad.wdev_list[0], 0) == 1);
    assert(channel_rx(&ad, ad.wdev_list[1], 0) == 36);
    assert(channel_rx(&ad, ad.wdev_list[0], 11) == 11);
    assert(channel_rx(&ad, ad.wdev_list[1], 149) == 149);
    assert(channel_rx(&ad, ad.wdev_list[1], 44) == 44); /* scan channel wins */
    puts("PASS: profile orders, peers, multiple BSSes, missing bands, and scan channels");
    return 0;
}
'''


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    subprocess.run(['tar', '-xJf', str(archive.resolve()), '-C', str(root)], check=True)
    baseline = fragments(*((root / name).read_text() for name in paths))
    for patch in sorted((package / 'patches').glob('*.patch')):
        subprocess.run(['patch', '--batch', '--fuzz=0', '-p1', '-i', str(patch)],
                       cwd=root, check=True)
    patched = fragments(*((root / name).read_text() for name in paths))
    profile = (root / 'mt_wifi/embedded/common/cmm_profile.c').read_text()
    assert '(i == 1) && WMODE_CAP_2G(wdev->PhyMode)' in profile, '5 GHz-first 2G channel regression'
    ap_cfg = (root / 'mt_wifi/embedded/ap/ap_cfg.c').read_text()
    iwinfo_header = (repo / 'patches/mtwifi-iwinfo/src/mtwifi.h').read_text()
    channel_oid = int(re.search(r'^#define OID_GET_CHANNEL_LIST\s+(0x[0-9A-Fa-f]+)', iwinfo_header, re.M)[1], 16)
    assert channel_oid == 0x09D0 and 'case 0x09D0:' in ap_cfg, 'driver/iwinfo channel-list ABI mismatch'
    for name, (selection, channel, fn) in [('baseline', baseline), ('patched', patched)]:
        source = root / (name + '.c')
        binary = root / name
        source.write_text(harness.replace('SELECTION', selection).replace('CHANNEL', channel))
        subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu99', '-Wall', '-Wextra', '-Werror',
                        '-DDBDC_MODE', str(source), '-o', str(binary)], check=True)
        # Negative controls must fail on the unmodified vendor implementation.
        for mode in ('1', '2'):
            result = subprocess.run([str(binary), mode])
            assert result.returncode == (77 if name == 'baseline' else 0), (name, mode)
        if name == 'patched':
            subprocess.run([str(binary)], check=True)
            log = fn.index('"RX band mismatch:')
            lock = fn.index('NdisAcquireSpinLock(&(Queue->Lock))')
            assert log < lock, 'diagnostic still runs under queue lock'
            assert '__ratelimit(&rx_band_ratelimit)' in fn[:lock]
            assert 'DEFINE_RATELIMIT_STATE(rx_band_ratelimit, 5 * HZ, 1)' in fn
            assert 'LatchRfRegs.Channel' not in fn
            # Build the same vendor selection without DBDC support as well.
            compile_only = root / 'single-radio.c'
            compile_only.write_text(source.read_text().split('static void init(', 1)[0])
            subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu99', '-Wall', '-Werror',
                            '-Wno-unused-function', '-c', str(compile_only),
                            '-o', str(root / 'single-radio.o')], check=True)
print('PASS: baseline reproduces both regressions; logging is rate-limited before the lock')
