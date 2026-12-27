import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# arcoscreen lives at the repo root; arco_ams (a Klipper extra) under klippy-extras/
for p in (ROOT, os.path.join(ROOT, 'klippy-extras')):
    if p not in sys.path:
        sys.path.insert(0, p)
