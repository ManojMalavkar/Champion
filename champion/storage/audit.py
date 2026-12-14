"""Audit log: one row per tool call, kept in a local SQLite file.

Ported from mChampion ``storage/audit.py``. Each row records when, which
agent and tool, the arguments the model sent, the access level, the decision
(``allow``, ``block`` or ``error``), the reason and the size of the result.
Tool results themselves are not stored (they can contain model data).

The file (``storage.audit_db``, default ``champion.db``) is created with mode
600; the file tools cannot read it (database files are always blocked).

Step 4a adds the session change list (table ``changes``): at a write level
writes run without an approval prompt, so every change is recorded here and
shown with ``/changes``. One list per session (the same ``session_id`` as the
audit rows). Only metadata is stored (paths, sizes, a short summary); the
reverse patches used by ``/undo`` are files under ``.champion/backups``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

MAX_ARGUMENT_CHARS = 2000

SCHEMA = """CREATE TABLE IF NOT EXISTS tool_events (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    agent TEXT,
    tool TEXT NOT NULL,
    arguments TEXT,
    access_level TEXT,
    decision TEXT NOT NULL,
    reason TEXT,
    result_chars INTEGER,
    seconds REAL
)"""

COLUMNS = ("session_id", "ts", "agent", "tool", "arguments", "access_level", "decision",
           "reason", "result_chars", "seconds")

CHANGES_SCHEMA = """CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    agent TEXT,
    tool TEXT NOT NULL,
    action TEXT NOT NULL,
    path TEXT NOT NULL,
    new_path TEXT,
    size_before INTEGER,
    size_after INTEGER,
    detail TEXT,
    undo TEXT,
    group_id TEXT,
    undone_by INTEGER
)"""

CHANGE_COLUMNS = ("id", "session_id", "ts", "agent", "tool", "action", "path", "new_path", "size_before",
                  "size_after", "detail", "undo", "group_id", "undone_by")
ACTIONS = ("created", "modified", "moved", "renamed", "copied", "permissions", "deleted", "compressed",
           "extracted", "undone")

# CR-24.11 (AM5 round 3: the terminal capture lost part of the final answer): the final answer of every turn as
# given to the interface (credentials redacted), with task, turn, route, run folders and usage. Same file (mode
# 600, never readable by the file tools); rows older than storage.answer_retention_days are deleted.
ANSWERS_SCHEMA = """CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    task_id TEXT,
    turn INTEGER,
    route TEXT,
    user_request TEXT,
    text TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    chars INTEGER,
    redacted INTEGER,
    cut INTEGER,
    run_folders TEXT,
    tokens INTEGER,
    model_calls INTEGER
)"""

ANSWER_COLUMNS = ("session_id", "ts", "task_id", "turn", "route", "user_request", "text", "sha256", "chars",
                  "redacted", "cut", "run_folders", "tokens", "model_calls")


BUSY_WARNING = "audit database busy (another Champion session?); change count not shown"
START_WARNING = ("audit database busy at start (another Champion session?); Champion goes on, and each tool "
                 "call first waits for it")
START_WAIT = 1.0  # CR-18.1: seconds the start waits before going on without the tables


class AuditBusy(RuntimeError):
    """CR-18: the audit database stayed locked (another Champion session on the same file)."""


def _locked(exc: BaseException) -> bool:
    text = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in text or "busy" in text)


class AuditLog:
    """CR-18 (Linux 2 Dec 2026: chat and TUI crashed with "database is locked" on the shared NFS database):
    lock wait ``lock_timeout`` s (``storage.lock_timeout_seconds``, default 30; WAL stays off: not safe on
    NFS); writes retry ``retries`` times, then raise AuditBusy; ``writable()`` checks before an action;
    display reads never raise for a lock: last known value and ``warning`` (``take_warning()``)."""

    def __init__(self, path: str | Path = ":memory:", lock_timeout: float = 30.0, retries: int = 3,
                 pause: float = 0.5) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            file = Path(self.path)
            file.parent.mkdir(parents=True, exist_ok=True)
            if not file.exists():
                os.close(os.open(file, os.O_CREAT | os.O_WRONLY, 0o600))
        self.lock_timeout, self.retries, self.pause = float(lock_timeout), max(int(retries), 1), float(pause)
        self._db = sqlite3.connect(self.path, check_same_thread=False, timeout=self.lock_timeout)
        self._lock = threading.Lock()
        self.session_id = uuid.uuid4().hex
        self.warning = ""
        self._last_changes: list[dict] = []
        self._last_count = 0
        self._ready = False  # CR-18.1 (Linux 5 Dec 2026: champion chat crashed at start while the file was locked)
        if not self._try_ready(START_WAIT):
            self.warning = START_WARNING

    def _create(self) -> None:
        """The tables (caller holds ``_lock``); later writes do it when the start could not."""
        if not self._ready:
            self._db.execute(SCHEMA)
            self._db.execute(CHANGES_SCHEMA)
            self._db.execute(ANSWERS_SCHEMA)
            self._db.commit()
            self._ready = True

    def _try_ready(self, wait: float | None = None) -> bool:
        """CR-18.1: create the tables once (``wait`` s, default the lock wait); False if locked, never raises
        for a lock."""
        if self._ready:
            return True
        with self._lock:
            try:
                if wait is not None:
                    self._db.execute(f"PRAGMA busy_timeout = {int(wait * 1000)}")
                self._create()
            except sqlite3.OperationalError as exc:
                try:
                    self._db.rollback()
                except sqlite3.Error:
                    pass
                if not _locked(exc):
                    raise
            finally:
                if wait is not None:
                    self._db.execute(f"PRAGMA busy_timeout = {int(self.lock_timeout * 1000)}")
        return self._ready

    def _read(self, query: str, params: tuple, wait: float | None):
        """CR-18.2: one read; ``wait`` (s) instead of the lock wait for display reads that must not block."""
        with self._lock:
            if wait is not None:
                self._db.execute(f"PRAGMA busy_timeout = {int(wait * 1000)}")
            try:
                return self._db.execute(query, params).fetchall()
            finally:
                if wait is not None:
                    self._db.execute(f"PRAGMA busy_timeout = {int(self.lock_timeout * 1000)}")

    def _write(self, work):
        """Run ``work`` under the lock; a lock error is retried, then AuditBusy (fail closed)."""
        for attempt in range(self.retries):
            try:
                with self._lock:
                    self._create()
                    return work()
            except sqlite3.OperationalError as exc:
                with self._lock:
                    try:
                        self._db.rollback()
                    except sqlite3.Error:
                        pass
                if not _locked(exc):
                    raise
                if attempt + 1 == self.retries:
                    raise AuditBusy(f"audit database {self.path} is locked (another Champion session?); "
                                    f"tried {self.retries} times with a {self.lock_timeout:g} s wait") from exc
                time.sleep(self.pause)

    def writable(self) -> None:
        """CR-18: before an action - raises AuditBusy if no audit row could be written now."""
        def check() -> None:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.rollback()
        self._write(check)

    def take_warning(self) -> str:
        """The display warning of the last reads (once), or ""."""
        warning, self.warning = self.warning, ""
        return warning

    def record(self, *, tool: str, arguments: dict, access_level: str, decision: str,
               reason: str = "", result_chars: int = 0, seconds: float = 0.0, agent: str = "") -> int | None:
        """Write one row; returns its row ID (M6: ``audit_id`` of the runtime state)."""
        args = json.dumps(arguments, default=str, ensure_ascii=False)[:MAX_ARGUMENT_CHARS]
        row = (self.session_id, datetime.now(timezone.utc).isoformat(timespec="milliseconds"), agent, tool,
               args, access_level, decision, reason[:MAX_ARGUMENT_CHARS], result_chars, round(seconds, 4))
        def insert() -> int | None:
            cursor = self._db.execute(
                f"INSERT INTO tool_events ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})", row)
            self._db.commit()
            return cursor.lastrowid
        return self._write(insert)

    def record_answer(self, *, text: str, task_id: str, turn: int, route: str, user_request: str = "",
                      run_folders: list[str] | None = None, tokens: int = 0, model_calls: int = 0,
                      max_chars: int = 200_000, retention_days: int = 90) -> tuple[int | None, str]:
        """CR-24.11: the final answer exactly as given to the interface, with its SHA-256 (of the delivered text).
        Credentials are redacted before storing (``redacted`` = 1 then; the SHA stays the one of the delivered
        text); longer answers are cut at ``max_chars`` (``cut`` = 1). Rows older than ``retention_days`` days are
        deleted. Returns (row id, SHA-256)."""
        import hashlib

        from champion.execution.commands import redact

        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        stored, hidden = redact(text)
        request, hidden_request = redact(user_request or "")
        cut = len(stored) > max_chars
        now = datetime.now(timezone.utc)
        row = (self.session_id, now.isoformat(timespec="milliseconds"), task_id, int(turn), route,
               request[:MAX_ARGUMENT_CHARS], stored[:max_chars], sha, len(text), int(bool(hidden or hidden_request)),
               int(cut), json.dumps(run_folders or []), int(tokens), int(model_calls))

        def insert() -> int | None:
            if retention_days and retention_days > 0:
                limit = (now.timestamp() - retention_days * 86400)
                self._db.execute("DELETE FROM answers WHERE ts < ?",
                                 (datetime.fromtimestamp(limit, timezone.utc).isoformat(timespec="milliseconds"),))
            cursor = self._db.execute(f"INSERT INTO answers ({', '.join(ANSWER_COLUMNS)}) VALUES "
                                      f"({', '.join('?' * len(ANSWER_COLUMNS))})", row)
            self._db.commit()
            return cursor.lastrowid
        return self._write(insert), sha

    def answers(self, *, this_session: bool = True) -> list[dict]:
        query = f"SELECT id, {', '.join(ANSWER_COLUMNS)} FROM answers"
        params: tuple = ()
        if this_session:
            query, params = query + " WHERE session_id = ?", (self.session_id,)
        rows = self._read(query + " ORDER BY id", params, None)
        return [dict(zip(("id", *ANSWER_COLUMNS), row)) for row in rows]

    def recent(self, limit: int = 20, *, this_session: bool = True) -> list[dict]:
        query = f"SELECT {', '.join(COLUMNS)} FROM tool_events"
        params: tuple = ()
        if this_session:
            query += " WHERE session_id = ?"
            params = (self.session_id,)
        query += " ORDER BY id DESC LIMIT ?"
        if not self._try_ready():
            return []
        with self._lock:
            rows = self._db.execute(query, params + (limit,)).fetchall()
        return [dict(zip(COLUMNS, row)) for row in reversed(rows)]

    # ------------------------------------------------------------ change list

    def record_change(self, *, tool: str, action: str, path: str, new_path: str | None = None,
                      size_before: int | None = None, size_after: int | None = None, detail: str = "",
                      undo: dict | None = None, group_id: str = "", agent: str = "") -> int:
        """Add one change of this session; returns its number in the session list (1, 2, ...)."""
        if action not in ACTIONS:
            raise ValueError(f"unknown change action {action!r}")
        row = (self.session_id, datetime.now(timezone.utc).isoformat(timespec="milliseconds"), agent, tool,
               action, str(path), None if new_path is None else str(new_path), size_before, size_after,
               detail[:MAX_ARGUMENT_CHARS], None if undo is None else json.dumps(undo), group_id)
        def insert() -> int:
            self._db.execute("INSERT INTO changes (session_id, ts, agent, tool, action, path, new_path, "
                             "size_before, size_after, detail, undo, group_id) VALUES "
                             "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
            self._db.commit()
            (count,) = self._db.execute("SELECT COUNT(*) FROM changes WHERE session_id = ?",
                                        (self.session_id,)).fetchone()
            return count
        return self._write(insert)

    def session_changes(self, strict: bool = False, wait: float | None = None) -> list[dict]:
        """This session's changes, oldest first, each with its ``number`` and decoded ``undo``. CR-18: a lock
        returns the last known list and sets ``warning`` (display); ``strict`` (/undo) raises AuditBusy. ``wait``: seconds
        to wait for a lock (default the lock wait; the TUI refresh uses a short one, CR-18.2)."""
        if not self._try_ready(wait):
            if strict:
                raise AuditBusy(f"audit database {self.path} is locked (another Champion session?)")
            self.warning = BUSY_WARNING
            return [dict(c) for c in self._last_changes]
        try:
            rows = self._read(f"SELECT {', '.join(CHANGE_COLUMNS)} FROM changes WHERE session_id = ? ORDER BY id",
                              (self.session_id,), wait)
        except sqlite3.OperationalError as exc:
            if not _locked(exc):
                raise
            if strict:
                raise AuditBusy(f"audit database {self.path} is locked (another Champion session?)") from exc
            self.warning = BUSY_WARNING
            return [dict(c) for c in self._last_changes]
        result = []
        for number, row in enumerate(rows, start=1):
            item = dict(zip(CHANGE_COLUMNS, row))
            item["number"] = number
            item["undo"] = json.loads(item["undo"]) if item["undo"] else None
            result.append(item)
        self._last_changes, self._last_count = result, len(result)
        return result

    def change_count(self, wait: float | None = None) -> int:
        """CR-18: for display; a lock gives the last known count and sets ``warning``."""
        if not self._try_ready(wait):
            self.warning = BUSY_WARNING
            return self._last_count
        try:
            ((count,),) = self._read("SELECT COUNT(*) FROM changes WHERE session_id = ?", (self.session_id,), wait)
        except sqlite3.OperationalError as exc:
            if not _locked(exc):
                raise
            self.warning = BUSY_WARNING
            return self._last_count
        self._last_count = count
        return count

    def mark_undone(self, change_id: int, by_number: int) -> None:
        def update() -> None:
            self._db.execute("UPDATE changes SET undone_by = ? WHERE id = ? AND session_id = ?",
                             (by_number, change_id, self.session_id))
            self._db.commit()
        self._write(update)

    def close(self) -> None:
        with self._lock:
            self._db.close()
