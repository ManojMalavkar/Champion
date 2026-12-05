# CR-18: a locked audit database never crashes Champion (core part, 4 Dec 2026)

Linux 2 Dec 2026: `champion chat` crashed in `turn_summary` -> `AuditLog.change_count()`, the TUI in
`session_changes()`, both `sqlite3.OperationalError: database is locked`: every session and worktree uses the
same `storage.audit_db` on the network file system.

What changed (`champion/storage/audit.py` and its callers):

* Lock wait `storage.lock_timeout_seconds` (default 30, at most 600; in `config.example.yaml`). WAL stays off
  (not safe on NFS).
* Writes (`record`, `record_change`, `mark_undone`) retry a lock error (3 times, 0.5 s apart), then raise
  `AuditBusy`.
* Before every guarded tool call `AuditLog.writable()` checks with `BEGIN IMMEDIATE` that a row can be
  written. If not: `ERROR: not run: audit database ... is locked ...; nothing was done`. The tool event row
  is written after the call (as before); a lock at that moment adds `WARNING: the audit row of this call
  was not written` to the result instead of crashing. A change row that cannot be written gives an ERROR
  that says the action may have run and is not in `/changes` / `/undo`.
* Display reads (`change_count`, `session_changes` for the turn summary and `/changes`) return the last
  known value and set one warning; the chat prints `  Note: audit database busy (another Champion
  session?); change count not shown` and goes on.
* `/undo` reads the list strictly: a lock gives "...; nothing was undone, try /undo again". A file put back
  whose list entry cannot be marked says so.
* `champion doctor`: the audit database row is WARN "locked by another process now" while another
  connection holds a write lock.

Not in CR-18: one audit database per worktree, WAL. TUI part (`refresh_state` keeps the previous
`files_affected`, warning in the status line) is on `track/tui` after it merges `main`.

Tests: `tests/test_cr18_audit_lock.py` (6: display reads and fail-closed writes with a second connection
holding EXCLUSIVE; a guarded tool is not run while locked and runs after; a chat turn ends normally with the
note; /undo refuses a stale list; config value and check; doctor WARN). Mutations R1-R5 caught (no pre-check,
count raises, undo not strict, no chat note, runtime ignores the timeout).

Linux check: two `champ` sessions on the same config; in one, `sqlite3 <audit_db> 'BEGIN EXCLUSIVE; SELECT
1;'` is too short to see it, so use `champion doctor` while the other session is in a long tool call, or the
Python one-liner in the morning checklist.

## CR-18.1 (5 Dec 2026): Champion starts while the file is locked

Linux 5 Dec 2026 (morning check item 5, another process held `BEGIN EXCLUSIVE`): `champ pydyna chat` crashed
at start in `AuditLog.__init__` (CREATE TABLE IF NOT EXISTS needs the lock) with AuditBusy after 3 x 30 s.
Now the start waits `START_WAIT` (1 s), then goes on without the tables and the banner says `Note: audit
database busy at start (another Champion session?); Champion goes on, and each tool call first waits for it`.
Every write (and `writable()` before a tool) first makes the tables, so a tool is still refused while the
file is locked; display reads give the last known value. Tests: 3 more in `tests/test_cr18_audit_lock.py`
(new and existing file locked at start; the banner note). Mutations S1 (old crashing start), S2 (no note), S3
(writes do not make the tables) caught.

## CR-18.2 (5 Dec 2026): display reads with a short wait (for the TUI)

`session_changes(wait=...)` and `change_count(wait=...)`: seconds to wait for a lock instead of
`storage.lock_timeout_seconds`, for the TUI refresh (every 2 s on its UI thread: a 30 s wait would freeze it).
Default unchanged. Test: a locked read with `wait=0.05` returns the last known value in under 2 s (mutation W1
caught).
