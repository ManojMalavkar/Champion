# CR-23.1 Grant lifetime and the permission class (9 Dec 2026, T1.5a step 1)

Why: T1.5a U4 - reuse permissions only within their scope and lifetime; expired grants fail closed.

* `policy/access.py`: `Folder.until` (aware datetime, optional) and `Folder.session`; `entry_for` skips ended
  grants, so the path falls back to the next entry or "everything else" (fail closed); `table` shows a lifetime
  column (saved / session / until ... / EXPIRED ...) only when a folder has one; `save` writes `until` and never
  writes session grants; `apply_entries` reads `until` (ISO 8601, local time without a zone) and warns on an
  ended one.
* `/access add PATH read|edit|none [until <ISO>] [session]` (an end in the past is refused); `/access` and
  `champion access list` show the lifetime; `/access remove N` revokes at once (unchanged).
* `execution/approval.py`: class `permission` with its warning (used by CR-23.3).

Tests: `tests/test_cr23_1_grants.py` (8); with the fail-closed filter disabled 2 fail (checked).
Serverless: 1164 passed, 7 skipped.
