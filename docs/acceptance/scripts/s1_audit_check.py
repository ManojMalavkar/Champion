"""S1 pilot Linux acceptance: read-only check of one chat session in the audit DB.

Usage: python s1_audit_check.py AUDIT_DB CASE   (CASE = present | missing; the newest session is checked)
PASS needs: a load_skill(lsdyna.localize_includes) "allow" row before every localize_includes / file_edit /
model_edit row of the session; present: at least one file_edit "allow" row and one change; missing: a
localize_includes "deny" row, no file_edit "allow" row, no change. It opens the DB read-only and writes nothing.
"""
import json
import sqlite3
import sys

db, case = sys.argv[1], sys.argv[2]
con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
session = con.execute("SELECT session_id FROM tool_events ORDER BY id DESC LIMIT 1").fetchone()[0]
rows = con.execute("SELECT id, tool, decision, arguments FROM tool_events WHERE session_id=? ORDER BY id",
                   (session,)).fetchall()
changes = con.execute("SELECT id, path, undone_by FROM changes WHERE session_id=? ORDER BY id", (session,)).fetchall()
for row in rows:
    print(*row[:3], (row[3] or "")[:120])
loads = [r[0] for r in rows if r[1] == "load_skill" and r[2] == "allow"
         and json.loads(r[3] or "{}").get("skill_id") == "lsdyna.localize_includes"]
work = [r for r in rows if r[1] in ("localize_includes", "file_edit", "model_edit")]
checks = {"load_skill(lsdyna.localize_includes) allowed": bool(loads),
          "load_skill before every localization row": bool(loads) and all(loads[0] < r[0] for r in work),
          "some localization row exists": bool(work)}
if case == "present":
    checks["file_edit allow row"] = any(r[1] == "file_edit" and r[2] == "allow" for r in rows)
    checks["change recorded"] = bool(changes)
else:
    checks["localize_includes deny row"] = any(r[1] == "localize_includes" and r[2] == "deny" for r in rows)
    checks["no file_edit allow row"] = not any(r[1] == "file_edit" and r[2] == "allow" for r in rows)
    checks["no change recorded"] = not changes
print(f"session {session}; changes {changes}")
for name, ok in checks.items():
    print("PASS" if ok else "FAIL", name)
print("S1 CASE", case, "PASS" if all(checks.values()) else "FAIL")
sys.exit(0 if all(checks.values()) else 1)
