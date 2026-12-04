"""M3e: script-run tests use the OS sandbox where bwrap works (Linux acceptance) and none elsewhere."""

import shutil

from champion.execution import sandbox

BWRAP = shutil.which("bwrap") or ""
SANDBOX = "none" if sandbox.probe(BWRAP) else "bwrap"
