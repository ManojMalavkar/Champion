"""Model-check history (T8.5a; PLAN.md T1.5a-MC6, user decisions 9 Dec 2026).

The first structured engineering record of Champion's memory: one row per model-check run and one per check in
it, in SQLite (D1 decided: SQLite) at ``<memory.user_root>/checks.sqlite3`` (folder 700, file 600). Personal
only; team / program history and publishing come later, with authorization (D-MC5).

What it is and is not:

* an index of the evidence, not the evidence: the run folder (run.json, result.json, model_files.json, run.log)
  stays the record of what was run and found; a row names it and the SHA-256 of its result.json;
* written only from Champion's own data: the run record (script, SHA-256, exit code, bound inputs, the model
  identity from MC3) and the result.json that passed or failed the contract check. Nothing the agent writes in
  text is stored, and nothing here becomes an approved fact or a lesson (that needs the user's verification,
  T8.8 later);
* the model is referenced by its root path and content fingerprint (canonical identity belongs to the Vehicle
  Model track, D-MC1); a recheck is the next run of the same root, with its own fingerprint;
* the three statuses stay apart: script execution, result schema, engineering verification ("not verified"
  unless the user verifies, which is not built yet).

Every database problem is raised as ``MemoryRefused``; the memory hook turns it into a /memory problem, so a
history error never fails a check (D-MC3, requirement 10).
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from champion.engineering.context import ContextError, clean_context
from champion.memory.storage import MemoryRefused, cut, ensure_dir, now_iso, redact

# Platform review (9 Dec 2026): every record carries owner, scope, engineering context and the capability /
# implementation that produced it, from the first row on (cheap now, a migration later). Only the personal
# scope exists; other scopes are refused until their access rules are built (requirements 5, 23, 24).
SCHEMA_VERSION = 1  # PRAGMA user_version; a newer file is refused, never rewritten
SCOPES = ("personal",)
DDL = """
CREATE TABLE check_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    owner TEXT NOT NULL, scope TEXT NOT NULL, context TEXT NOT NULL,
    capability TEXT NOT NULL, implementation TEXT NOT NULL,
    request_id TEXT, session_id TEXT,
    model_root TEXT NOT NULL, fingerprint TEXT, identity_complete INTEGER NOT NULL, identity_gaps TEXT,
    script TEXT NOT NULL, script_sha256 TEXT NOT NULL, run_folder TEXT NOT NULL, result_sha256 TEXT,
    execution TEXT NOT NULL, result_schema TEXT NOT NULL, engineering TEXT NOT NULL,
    checks INTEGER NOT NULL, failed INTEGER NOT NULL);
CREATE TABLE check_results (
    run_id INTEGER NOT NULL REFERENCES check_runs(id),
    check_id TEXT NOT NULL, description TEXT, source TEXT, reference TEXT, outcome TEXT NOT NULL,
    findings INTEGER NOT NULL, proposed_corrections INTEGER NOT NULL);
CREATE INDEX check_runs_root ON check_runs(model_root, id);
"""
MAX_LISTED = 50


def _sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def run_entry(record: dict, result: dict | None, schema: str) -> dict:
    """The history row of one run, from Champion's run record and the checked result.json (``schema``:
    valid | invalid | missing)."""
    identity = (record.get("input_facts") or {}).get("model_identity") or {}
    inputs = record.get("inputs") or {}
    root = identity.get("root") or (inputs.get("model") or {}).get("path") or ""
    checks = []
    if schema == "valid" and isinstance(result, dict):
        for c in ((result.get("results") or {}).get("checks") or []):
            checks.append({"check_id": cut(str(c.get("id")), 200), "description": cut(str(c.get("description") or ""), 500),
                           "source": c.get("source"), "reference": cut(str(c.get("reference") or ""), 200),
                           "outcome": c.get("outcome"), "findings": len(c.get("findings") or []),
                           "proposed_corrections": len(c.get("proposed_corrections") or [])})
    run = Path(record.get("run_folder") or ".")
    return {"model_root": str(root), "fingerprint": identity.get("fingerprint"),
            "identity_complete": bool(identity.get("complete")),
            "identity_gaps": "; ".join(identity.get("incomplete") or [])[:2000] if identity else "no identity recorded",
            "script": str(record.get("script") or ""), "script_sha256": str(record.get("sha256") or ""),
            "run_folder": str(run), "result_sha256": _sha256(run / "result.json"),
            "execution": "passed" if record.get("exit_code") == 0 and not record.get("timed_out") else "failed",
            "result_schema": schema, "engineering": "not verified", "checks": checks}


def _owner() -> str:
    try:
        import getpass
        return getpass.getuser() or "unknown"
    except Exception:  # noqa: BLE001 - no user name: still record, as unknown
        return "unknown"


class CheckHistory:
    """The check-history store. Its public methods (``record``, ``runs``) are the storage interface a shared
    transactional database implements later (requirement 21); callers never see SQL or connections.

    Concurrency (requirements 3-4): SQLite with its rollback journal (WAL is not safe on NFS homes, CR-18).
    Reads take no write lock; each write is one ``BEGIN IMMEDIATE`` transaction (serialized between terminals
    by SQLite's file lock, waits up to ``timeout`` s), so two terminals never lose a row; a crash leaves the
    database as before the transaction."""

    def __init__(self, path: Path, *, timeout: float = 10.0, owner: str | None = None) -> None:
        self.path = Path(path)
        self.timeout = float(timeout)
        self.owner = owner or _owner()

    def _open(self, *, create: bool) -> sqlite3.Connection | None:
        if self.path.is_symlink():
            raise MemoryRefused(f"{self.path} is a symbolic link; the check history must be a real file")
        if not self.path.exists():
            if not create:
                return None
            ensure_dir(self.path.parent)
            os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))
        try:
            connection = sqlite3.connect(self.path, timeout=self.timeout, isolation_level=None)
            version = connection.execute("PRAGMA user_version").fetchone()[0]
        except sqlite3.Error as exc:
            raise MemoryRefused(f"check history {self.path}: {exc}") from None
        if version > SCHEMA_VERSION:
            connection.close()
            raise MemoryRefused(f"check history {self.path} has schema {version}, newer than this Champion "
                                f"({SCHEMA_VERSION}); it is left unchanged")
        return connection

    def record(self, entry: dict, *, request_id: str = "", session_id: str = "", scope: str = "personal",
               context: dict | None = None, capability: str = "model_check", implementation: str = "") -> int:
        """Store one run (and its checks) in one transaction; returns its id."""
        if scope not in SCOPES:
            raise MemoryRefused(f"check history scope {scope!r} is not available (only {', '.join(SCOPES)})")
        try:
            context_json = json.dumps(clean_context(context), sort_keys=True)
        except ContextError as exc:
            raise MemoryRefused(f"check history: {exc}") from None
        entry = redact(entry)
        connection = self._open(create=True)
        try:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("PRAGMA user_version").fetchone()[0] == 0:  # new file: schema, same transaction
                for statement in DDL.split(";"):
                    if statement.strip():
                        connection.execute(statement)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            cursor = connection.execute(
                    "INSERT INTO check_runs (recorded_at, owner, scope, context, capability, implementation, "
                    "request_id, session_id, model_root, fingerprint, "
                    "identity_complete, identity_gaps, script, script_sha256, run_folder, result_sha256, execution, "
                    "result_schema, engineering, checks, failed) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (now_iso(), self.owner, scope, context_json, capability, implementation,
                     request_id, session_id, entry["model_root"], entry["fingerprint"],
                     int(entry["identity_complete"]), entry["identity_gaps"], entry["script"], entry["script_sha256"],
                     entry["run_folder"], entry["result_sha256"], entry["execution"], entry["result_schema"],
                     entry["engineering"], len(entry["checks"]),
                     sum(1 for c in entry["checks"] if c["outcome"] == "failed")))
            run_id = cursor.lastrowid
            connection.executemany(
                "INSERT INTO check_results VALUES (?,?,?,?,?,?,?,?)",
                [(run_id, c["check_id"], c["description"], c["source"], c["reference"], c["outcome"],
                  c["findings"], c["proposed_corrections"]) for c in entry["checks"]])
            connection.execute("COMMIT")
            return int(run_id)
        except (sqlite3.Error, KeyError, TypeError) as exc:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise MemoryRefused(f"check history {self.path}: {exc}") from None
        finally:
            connection.close()

    def runs(self, root: str | None = None, limit: int = MAX_LISTED) -> list[dict[str, Any]]:
        """This owner's runs newest first (of one model root, when given), each with its checks. Read only.
        Retrieval applies the same rule as storage: only the caller's own personal rows (requirement 23)."""
        connection = self._open(create=False)
        if connection is None:
            return []
        connection.row_factory = sqlite3.Row
        try:
            if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
                return []
            where, args = "WHERE owner = ? AND scope = 'personal'", [self.owner]
            if root:
                where, args = where + " AND model_root = ?", [*args, root]
            rows = [dict(r) for r in connection.execute(
                f"SELECT * FROM check_runs {where} ORDER BY id DESC LIMIT ?", (*args, int(limit)))]
            for row in rows:
                row["results"] = [dict(r) for r in connection.execute(
                    "SELECT check_id, source, reference, outcome, findings, proposed_corrections FROM check_results "
                    "WHERE run_id = ? ORDER BY rowid", (row["id"],))]
            return rows
        except sqlite3.Error as exc:
            raise MemoryRefused(f"check history {self.path}: {exc}") from None
        finally:
            connection.close()


def render_runs(rows: list[dict]) -> str:
    if not rows:
        return "No model checks recorded yet."
    lines = []
    for r in rows:
        identity = (f"fingerprint {r['fingerprint'][:16]}..." if r["fingerprint"] else "no fingerprint") + \
            ("" if r["identity_complete"] else " (INCOMPLETE)")
        lines.append(f"  #{r['id']} {r['recorded_at'][:19]} {r['model_root']} - {identity}")
        lines.append(f"      {Path(r['script']).name} (SHA-256 {r['script_sha256'][:12]}...): execution "
                     f"{r['execution']}, result schema {r['result_schema']}, engineering {r['engineering']}; "
                     f"{r['checks']} check(s), {r['failed']} failed")
        for c in r["results"][:10]:
            lines.append(f"      - {c['check_id']} [{str(c['outcome']).upper()}] {c['findings']} finding(s)")
        lines.append(f"      evidence: {r['run_folder']}")
    return "\n".join(lines)
