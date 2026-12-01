"""``python -m champion.specialists.pydyna.dpfctl status|stop [--state-dir DIR]`` (T1.4b).

The DPF server Champion keeps running: show it or stop it. A separate module so ``python -m`` does
not run ``dpf_run`` a second time (the PyDyna package imports it; runpy warned on Linux, 1 Dec 2026).
"""

import sys

from champion.specialists.pydyna.dpf_run import main

if __name__ == "__main__":
    sys.exit(main())
