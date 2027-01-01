"""S1 pilot Linux acceptance: read-only check of the audit DB.

Usage: python s1_audit_check.py AUDIT_DB maxid            -> prints the largest tool_events id (0 if no DB)
       python s1_audit_check.py AUDIT_DB present|missing N -> checks the rows with id > N (one chat session)
PASS needs: a load_skill(lsdyna.localize_includes) "allow" row before every localize_includes / file_edit /
model_edit row; present: a file_edit "allow" row and a recorded change; missing: a localize_includes "deny" row,
no file_edit "allow" row, no change. The DB is opened with SQLite mode=ro (read-only); nothing is written.
"""
import json
import os
import sqlite3
import sys

db, case = sys.argv[1], sys.argv[2]
if case == "maxid":
    if not os.path.exists(db):
        print(0)
        sys.exit(0)
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
if case == "maxid":
    print(con.execute("SELECT COALESCE(MAX(id), 0) FROM tool_events").fetchone()[0])
    sys.exit(0)
after = int(sys.argv[3])
rows = con.execute("SELECT id, session_id, tool, decision, arguments FROM tool_events WHERE id > ? ORDER BY id",
                   (after,)).fetchall()
sessions = sorted({r[1] for r in rows})
changes = con.execute("SELECT id, path, undone_by FROM changes WHERE session_id IN (%s) ORDER BY id"
                      % ",".join("?" * len(sessions)), sessions).fetchall() if sessions else []
for r in rows:
    print(r[0], r[2], r[3], (r[4] or "")[:120])
loads = [r[0] for r in rows if r[2] == "load_skill" and r[3] == "allow"
         and json.loads(r[4] or "{}").get("skill_id") == "lsdyna.localize_includes"]
work = [r for r in rows if r[2] in ("localize_includes", "file_edit", "model_edit")]
checks = {"exactly one chat session after id %d" % after: len(sessions) == 1,
          "load_skill(lsdyna.localize_includes) allowed": bool(loads),
          "load_skill before every localization row": bool(loads) and bool(work) and all(loads[0] < r[0] for r in work)}
if case == "present":
    checks["file_edit allow row"] = any(r[2] == "file_edit" and r[3] == "allow" for r in rows)
    checks["change recorded"] = bool(changes)
else:
    checks["localize_includes deny row"] = any(r[2] == "localize_includes" and r[3] == "deny" for r in rows)
    checks["no file_edit allow row"] = not any(r[2] == "file_edit" and r[3] == "allow" for r in rows)
    checks["no change recorded"] = not changes
print(f"sessions {sessions}; changes {changes}")
for name, ok in checks.items():
    print("PASS" if ok else "FAIL", name)
print("S1 AUDIT", case, "PASS" if all(checks.values()) else "FAIL")
sys.exit(0 if all(checks.values()) else 1)
