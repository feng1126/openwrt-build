#!/usr/bin/env python3
"""Build the pinned HG firmware using the same entry point as OpenWrt."""
from pathlib import Path
import runpy
runpy.run_path(str(Path(__file__).resolve().parents[1] /
                  'local_packages/mtkwifi/mtwifi-an7581/experimental/opennpu/build.py'),
               run_name='__main__')
