#!/usr/bin/env python3
"""Apply narrow source compatibility edits before the vendor module build."""
from pathlib import Path
import sys
import re

root = Path(sys.argv[1])
source = root / "mt_wifi/embedded/ap/ap_cfg.c"
text = source.read_text()
old = "} else if (ifType == INT_APCLI) {\n\t\t\t\t\tif (ifIndex < MAX_MULTI_STA)"
assert text.count(old) == 1
text = text.replace(old, "}\n#ifdef APCLI_SUPPORT\n\t\t\t\telse if (ifType == INT_APCLI) {\n\t\t\t\t\tif (ifIndex < MAX_MULTI_STA)")
old = "} else if (ifType == INT_WDS) {\n\t\t\t\t\tif (ifIndex < MAX_WDS_ENTRY)"
assert text.count(old) == 1
text = text.replace(old, "}\n#endif\n#ifdef WDS_SUPPORT\n\t\t\t\telse if (ifType == INT_WDS) {\n\t\t\t\t\tif (ifIndex < MAX_WDS_ENTRY)")
old = "wdev = &pAd->WdsTab.WdsEntry[ifIndex].wdev;\n\t\t\t\t} else {"
assert text.count(old) == 1
text = text.replace(old, "wdev = &pAd->WdsTab.WdsEntry[ifIndex].wdev;\n\t\t\t\t}\n#endif\n\t\t\t\telse {")
for old in ("\tmm_segment_t orig_fs;", "\torig_fs = get_fs();\n\tset_fs(KERNEL_DS);", "\tset_fs(orig_fs);"):
    assert text.count(old) >= 1
    text = text.replace(old, "#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 10, 0)\n" + old + "\n#endif")
source.write_text(text)

source = root / "mt_wifi/embedded/ap/ap_data.c"
text = source.read_text()
old = "\tstruct _RTMP_CHIP_CAP *cap = hc_get_chip_cap(pAd->hdev_ctrl);\n\n\t/* 1: PWR_SAVE, 0: PWR_ACTIVE */"
assert text.count(old) == 1
source.write_text(text.replace(old, "#ifdef UAPSD_SUPPORT\n\tstruct _RTMP_CHIP_CAP *cap = hc_get_chip_cap(pAd->hdev_ctrl);\n#endif\n\n\t/* 1: PWR_SAVE, 0: PWR_ACTIVE */"))

header = root / "mt_wifi/embedded/include/rtmp_timer.h"
text = header.read_text()
old = "from_timer(pTimer,_timer,TimerObj)"
assert text.count(old) == 1
header.write_text(text.replace(old, "container_of(_timer, RALINK_TIMER_STRUCT, TimerObj)"))

source = root / "mt_wifi/embedded/ap/ap_mlme.c"
text = source.read_text()
old = "#include <stdarg.h>"
assert text.count(old) == 1
source.write_text(text.replace(old, "#include <linux/stdarg.h>"))
text = source.read_text()
old = "(pMbss) && (&pMbss->wdev) && (pMbss->wdev.DevInfo.WdevActive)"
assert text.count(old) == 1
source.write_text(text.replace(old, "(pMbss) && (pMbss->wdev.DevInfo.WdevActive)"))

header = root / "mt_wifi/include/os/rt_linux.h"
text = header.read_text()
old = "\tmm_segment_t\tfs;"
assert text.count(old) == 1
text = text.replace(old, "#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 10, 0)\n" + old + "\n#endif")
old = '#define  printk(fmt, ...) printk(KERN_CONT fmt, ##__VA_ARGS__)'
assert text.count(old) == 1
text = text.replace(old, '#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 10, 0)\n' + old + '\n#endif')
header.write_text(text)

source = root / "mt_wifi/os/linux/rt_linux.c"
text = source.read_text()
old = "\t\tpOSFSInfo->fs = get_fs();\n\t\tset_fs(KERNEL_DS);"
assert text.count(old) == 1
text = text.replace(old, "#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 10, 0)\n" + old + "\n#endif")
old = "\t\tset_fs(pOSFSInfo->fs);"
assert text.count(old) == 1
text = text.replace(old, "#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 10, 0)\n" + old + "\n#endif")
for old in ("\tmm_segment_t orig_fs;", "\torig_fs = get_fs();", "\tset_fs(KERNEL_DS);", "\tset_fs(orig_fs);"):
    pattern = r"(?m)^" + re.escape(old) + r"$"
    assert re.search(pattern, text)
    text = re.sub(pattern, lambda match: "#if LINUX_VERSION_CODE < KERNEL_VERSION(5, 10, 0)\n" + match.group() + "\n#endif", text)
source.write_text(text)

header = root / "mt_wifi/embedded/include/security/sec_cmm.h"
text = header.read_text()
old = "#ifdef SUPP_SAE_SUPPORT\n#include \"security/sae_cmm.h\""
assert text.count(old) == 1
header.write_text(text.replace(old, "#if defined(DOT11_SAE_SUPPORT) || defined(SUPP_SAE_SUPPORT)\n#include \"security/sae_cmm.h\""))

source = root / "mt_wifi/embedded/ap/ap.c"
text = source.read_text()
old = "#if defined(CONFIG_AP_SUPPORT) && defined(CONFIG_STA_SUPPORT)\n\tstruct _RTMP_ADAPTER *pAd = (struct _RTMP_ADAPTER *)wdev->sys_handle;\n#endif\t/* CONFIG_AP_SUPPORT && CONFIG_STA_SUPPORT */"
assert text.count(old) == 1
source.write_text(text.replace(old, "\tstruct _RTMP_ADAPTER *pAd = (struct _RTMP_ADAPTER *)wdev->sys_handle;"))
