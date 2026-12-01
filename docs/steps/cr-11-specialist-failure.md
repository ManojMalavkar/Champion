# CR-11: a failed specialist says why and what it changed

Branch `main`, built 28 Nov 2026 on top of `dd51270` (CR-6 + CR-10). Committed and pushed 28 Nov 2026
(user OK), merged into `track/pydyna`; Linux re-run pending.

## Why

Linux live run after CR-6 + CR-10 (`track/pydyna` `764bc5e`, 726 passed, `pydyna_code` on
`atlas/glm-5.3-flash`, the rest on `atlas/gpt-oss-120b`):

* "Write a PyDyna script shell_part.py ...": the orchestrator sent the request without added
  values (CR-6). PyDyna/Code used both templates, 9 lookups, both checks, and created
  `shell_part.py` (`ro=7.85e-9`). Then the PyDyna group failed: `ERROR: specialist PyDyna failed
  (ModelBehaviorError)`. Champion told the user the script could not be created; `/changes` listed it.
* The reason could not be found: no code writes to `storage.log_dir`; the audit row (`tool_events`)
  kept only the error type; the failure function dropped the message.
* "Save the same script as pandas.py." went to `pydyna_agent` (CR-6); no code, no file. The PyDyna
  leader still added values for its Code sub-agent (density, yield stress, plate) - a track issue.

## Change

* `orchestrator.failure_detail(error)`: for a `ModelBehaviorError` (what the model sent: a tool it
  does not have, invalid JSON, no final answer) `: <message>`, whitespace folded, at most
  `FAILURE_DETAIL_CHARS` (300). Other errors keep only the type (API error messages can contain
  request details). `specialist_failure` uses it.
* The specialist wrapper (`build_specialist_tool`) counts the changes before the run; a result
  starting `ERROR: specialist ` gets `changes.changes_note()`: "Changes made before the failure
  (they stay; /changes lists them, /undo removes them): created shell_part.py (by PyDyna/Code). Tell
  the user about them; never say that nothing was created or changed." For a group the note is added
  at each level.
* Rules: orchestrator (tell the user those files exist) and group leaders (include the line).
* `guard.run_guarded_async`: the audit `reason` of an `ERROR:` result keeps 500 characters (was 200).

## Tests

`tests/test_cr11_specialist_failure.py` (5): a scripted specialist creates `x.py`, then its model
raises `ModelBehaviorError` -> the orchestrator receives the reason and the changes note, the file
stays, the audit row has decision `error` and the reason; no change -> no note; other errors only the
type; the reason is one short line; the rules. Mutations: no reason (2 failed), no changes note (1),
reason for every error (1).

Serverless: `main` 529 passed on openai-agents 0.24.0 and 0.26.0; applied on `track/pydyna` `764bc5e`:
726 passed, 5 skipped.

## Linux check after the push

`git pull`, `pytest -q`, then step 1 of the last run again. If PyDyna fails again, the answer and the
audit row show the reason:

```bash
DB=$(CHAMPION_CONFIG=$REPO/config/config.yaml PYTHONPATH=$REPO python -c "import sys; from champion.cli import main; sys.exit(main())" doctor | grep -o '/[^ ]*champion.db' | head -1)
sqlite3 "$DB" "SELECT ts, agent, tool, decision, reason FROM tool_events WHERE decision='error' ORDER BY id DESC LIMIT 5;"
```

The reason decides the T1.2.3 fix (unknown tool, invalid JSON or no final answer).

## Linux check (29 Nov 2026)

`72176f4`: 731 passed. Step 1 again: passed, no failure (9 model calls); `shell_part.py` created and
reported correctly. So CR-11 was not exercised live; the only PyDyna error row in `tool_events` is the
one from before CR-11 ("specialist PyDyna failed (ModelBehaviorError)", type only). The failure is
intermittent (1 of 3 runs); the next one will show its reason.
