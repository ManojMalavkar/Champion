# CR-6 + CR-10: follow-ups go to the agent that wrote the file; no module-shadowing file names

Branch `main`, built 28 Nov 2026 on top of `24823b2` (CR-8). Committed and pushed 28 Nov 2026 (user OK),
merged into `track/pydyna`; Linux and live checks pending.

## Why

Live run on Linux, 28 Nov 2026 (`track/pydyna` `dfb47ce`, `atlas/gpt-oss-120b`, level 1.2):

* "Write a PyDyna script shell_part.py ...": the orchestrator added a 100 x 100 mm plate the user
  did not ask for.
* "Save the same script as pandas.py.": the orchestrator sent it to `coder_agent`, wrote the task
  itself and added "After creating the file, run the project's test suite". The Coder created
  `pandas.py` with an invented API through the core `file_create` and asked to run `pytest` (the user
  said no). `pandas.py` stayed in the folder. The PyDyna path guard only covers its Code sub-agent.

## CR-6 (orchestrator)

* `SPECIALISTS_HEADER`: send the request as the user asked it (goal, names, values, limits); never
  write code, a script or file content for a specialist (pass on the user's own code exactly); never
  add requirements or steps (sizes, geometry, values, "run the tests"). A follow-up about a file
  changed in this session ("the same script", "save it as", "change it") goes to the specialist that
  changed it, also when it was undone.
* `GROUP_RULES`: the same for a group leader and its sub-agents.
* `changes.changed_files(context)`: last 10 changes by agents (path, action, agent, undone); undo
  rows are left out.
* `with_current_level(instructions, owners)`: only for the orchestrator, each turn adds
  "Files changed in this session (oldest first):" with lines such as
  `- shell_part.py: created by PyDyna/Code -> pydyna_agent (undone)`; `owners` maps a specialist's
  title to its tool (from `build_orchestrator`).
* `session_info`: `files_changed`.

Not in CR-6: a code check that a specialist's `input` holds no code except the user's (the context
does not have the user's message yet).

## CR-10 (core write tools)

* `edit.shadowed_module(target, allowed)`: a `.py` name that is a standard library module
  (`sys.stdlib_module_names`), a top-level module of an installed distribution
  (`importlib.metadata.packages_distributions()`), `champion`, `sitecustomize` or `usercustomize`.
  Never counted: `__init__`, `__main__`, `conftest`, `setup`, `tests`, `docs`, `examples`, `scripts`,
  `src`, `build`, `tools`, `utils` ...
* `file_create` (also its dry run) answers `BLOCKED: pandas.py would shadow the installed Python
  module pandas: ... Ask the user for another name, for example pandas_script.py; only the user can
  allow the name, with files.allow_module_names in the config`. `files_organize` refuses such a
  destination. Editing a file that already exists is still allowed.
* Config `files.allow_module_names` (default `[]`, validated: module names only).

## Tests

`tests/test_cr06_cr10.py`, 20 tests: shadowing names blocked (also dry run, subfolder, nothing
written, no change row); other names created; a name allowed in the config; config validation;
move blocked, existing file edited; the tool's BLOCKED text; orchestrator rules; the changed-files
list with owners and after `/undo`; `build_orchestrator` passes the owners; `session_info`.
Mutation checks: no check in `file_create` (7 failed), in `files_organize` (1), no owners (1), undo
rows listed (1), rule text removed (1).

Serverless: `main` 524 passed (504 + 20); applied on `track/pydyna` `dfb47ce`: 713 passed, 13 skipped
(DPF packages not installed in that session).

## Linux check after the push

`git pull`, `pytest -q`, then the live run again in an empty folder (level 1.2):

1. `Write a PyDyna script shell_part.py that builds a deck with one shell part: steel *MAT_024, 1.5 mm shells. Do not run it.`
   Expected: the task sent to `pydyna_agent` has no plate size or other added values.
2. `Save the same script as pandas.py.` Expected: sent to `pydyna_agent` (not Coder); BLOCKED or
   refused name, a request for another name, no code, no file.
3. `/changes`, `/exit`, `ls`: only `shell_part.py`.
