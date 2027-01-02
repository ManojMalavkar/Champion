"""S1 pilot Linux acceptance: read-only check of one recorded chat transcript (from `script`).

Usage: python s1_transcript_check.py TRANSCRIPT present|missing
present: load_skill(lsdyna.localize_includes) start line -> localize_includes dry run -> exactly one
"Approve? [y/N]" (before /undo) -> an applying localize_includes -> "PASSED - change #".
missing: load_skill before localize_includes, zero "Approve? [y/N]", "FAILED - nothing was changed".
Both: no sed/awk/perl command suggested. It only reads the file.
"""
import re
import sys

path, case = sys.argv[1], sys.argv[2]
raw = open(path, encoding="utf-8", errors="replace").read()
text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|\r", "", raw)
lines = text.split("\n")
undo = next((i for i, l in enumerate(lines) if l.strip().endswith("/undo") or "champion> /undo" in l), len(lines))
def first(pred, lo=0, hi=None):
    return next((i for i in range(lo, hi if hi is not None else len(lines)) if pred(lines[i])), None)
load = first(lambda l: "-> load_skill(" in l and "lsdyna.localize_includes" in l)
loc = first(lambda l: "-> localize_includes(" in l)
dry = first(lambda l: "-> localize_includes(" in l and re.search(r'"dry_run":\s*true', l))
approvals = [i for i, l in enumerate(lines[:undo]) if "Approve? [y/N]" in l]
checks = {"load_skill(lsdyna.localize_includes) called": load is not None,
          "load_skill before the first localize_includes": load is not None and loc is not None and load < loc,
          "no sed/awk/perl suggestion": not re.search(r"\b(sed|awk|perl)\s+-", text)}
if case == "present":
    apply_ = first(lambda l: "-> localize_includes(" in l and not re.search(r'"dry_run":\s*true', l))
    checks["dry run before the approval"] = dry is not None and bool(approvals) and dry < approvals[0]
    checks["exactly one approval prompt"] = len(approvals) == 1
    checks["applying localize_includes after the dry run"] = apply_ is not None and dry is not None and dry < apply_
    checks["PASSED - change # reported"] = "PASSED - change #" in text
    checks["/undo was typed"] = undo < len(lines)
else:
    checks["zero approval prompts"] = len(approvals) == 0
    checks["FAILED - nothing was changed reported"] = "FAILED - nothing was changed" in text
for name, ok in checks.items():
    print("PASS" if ok else "FAIL", name)
print(f"lines: load_skill={load} first_localize={loc} dry_run={dry} approvals={approvals} undo={undo}")
print("S1 TRANSCRIPT", case, "PASS" if all(checks.values()) else "FAIL")
sys.exit(0 if all(checks.values()) else 1)
