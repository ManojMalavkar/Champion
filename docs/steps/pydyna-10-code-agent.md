# PyDyna 10 - T1.2 PyDyna Code: checked templates, scripts written and checked, never run

Track T1, branch `track/pydyna` (merged `main` `c7cbea5` first, as `582fc8f`). Built 28 Nov 2026.

## User decisions (28 Nov 2026)

1. Use the core `file_create`, `file_write` and `code_check` tools; no PyDyna write tool.
2. Two checked templates now: deck skeleton; material, section and part. Contact, boundary
   condition, initial velocity, load curve and prescribed motion templates move to T1.6 skills.
3. Check the code text with `check_pydyna_script` before writing; then `code_check` and
   `check_pydyna_script` on the written file. Exact edits for fixes; stop after three
   unsuccessful correction attempts.
4. Templates use the offline keywords/Deck API, not DynaMech or another server-dependent pre API.
5. T1.2 creates and checks scripts only; it never runs them.

Follow-up (user, 28 Nov 2026, after the first build):

6. Keep the templates immutable; record their provenance and package compatibility.
7. Enforce authorized `.py` output paths.
8. Enforce the attempt limit in code: count only failed write/edit-and-validation cycles, stop
   after three, stop earlier if the code or the validation result does not change.
9. Confirm the Code agent has no execution, subprocess or M2 program tools.
10. Commit, but push only after the Linux and live level-1.2 checks (with `/changes` and `/undo`).

## What changed

| File | Change |
| --- | --- |
| `champion/specialists/pydyna/templates.py` (new) | `deck_skeleton` and `material_section_part` as text (never imported or run by Champion); `names()`, `get()`, `listing()`; the other five name T1.6 |
| `champion/specialists/pydyna/tools.py` | tool `pydyna_template` (right `none`, reads no file); Code tools: `pydyna_template`, `lookup_api`, `search_pydyna_api`, `lookup_keyword`, `check_pydyna_script` + core `file_create`, `file_edit`, `file_write`, `code_check` |
| `champion/specialists/pydyna/__init__.py` | Code instructions: offline API only (never DynaMech / `ansys.dyna.core.pre`), template first, the five writing steps (check text, `file_create`, `code_check` + `check_pydyna_script` on the file, exact `file_edit` fixes, stop after three), never run; descriptions updated |
| `champion/specialists/pydyna/api_catalog.py` | two catalog fixes (Findings 2 and 3) |
| `champion/specialists/pydyna/guard.py` (new) | wraps the three core write tools and the two validators for the Code sub-agent only (same names and arguments): output path rules and the code-enforced correction limit (below) |
| `tests/pydyna/test_pydyna_templates.py` (new) | 20 tests (Tests) |
| `tests/pydyna/test_pydyna_guard.py` (new) | 22 tests (Tests) |
| `tests/pydyna/test_pydyna_tools.py` | Code tool list; core tools keep their own rights; only Code has file tools |

### Guard (decisions 7 and 8, `guard.py`)

The core tools still do all the work (access level, path policy, approval, `/changes`, `/undo`,
audit); the wrappers only refuse or count.

* Output paths: a write or edit is `BLOCKED` (audit row `deny`, reason `pydyna guard: ...`)
  unless the file ends in `.py`, its name is letters, digits, `_`, `-` (starting with a letter or
  digit), it would not be imported instead of a module when a script in that folder runs
  (Python's standard modules, `ansys`, `pandas`, `numpy`, `champion`, `conftest`, `setup`,
  `sitecustomize`, `usercustomize`), and it is not inside Champion's own package (templates and
  guard included). Whether the folder may be written stays the core path policy's decision.
* Correction limit, per chat session and file: a cycle is a write or edit of the file followed
  by its validation (`check_pydyna_script` with `path`, `code_check`); it fails when a validation
  of the file reports a problem (a second failing validator in the same cycle counts once).
  The first write is the original, not a correction. After three failed correction cycles the
  validation result says `STOP` (`correction_attempts`) and every further write or edit of that
  file is `BLOCKED` for the session. It stops earlier when there is no progress: the code is
  back to an earlier failed version (same SHA-256), or a validator reports the same problems as
  in the previous failed cycle. Checks of code text, searches and lookups are not counted. A
  cycle in which both validators pass resets the count.
* Limits: a different file name starts its own count (the instructions forbid switching names);
  a new chat starts at zero.

### Templates: immutable, with provenance (decision 6)

`Template` is frozen, `TEMPLATES` a read-only mapping. Each template records the SHA-256 of its
code; `get` refuses a template whose code no longer matches (a change must update the hash and
be checked again). Recorded with each template: `provenance` (written for T1.2 from the
`lookup_api` records of ansys-dyna-core, not from DynaMech or server examples; decided by the
user), `api_names` (every PyDyna name it uses, each tested to be in the installed catalog),
`checked_with` (`0.12.1`). `pydyna_template` returns these with `compatibility`: "checked with
the installed ansys-dyna-core 0.12.1", or "not checked with this version; check_pydyna_script on
the text decides".

`file_edit` is a core tool too: it makes the exact edits of decision 3 (`old_text` -> `new_text`,
with `expected_sha256` from the last change). `file_write` replaces a whole file and asks first;
the instructions allow it only for a file the user names.

The Code sub-agent has no tool that runs anything (decision 9): every tool has right `none`,
`read` or `edit` (tested), no `shell_run`, `shell_pipeline`, `run_check` or program tool, and
none of its tools starts a process (`subprocess` is used only by `source_data.py`, the `git
clone` command-line script, which is no agent tool). `code_check` compiles, `check_pydyna_script`
reads the AST; neither imports or runs the script. A template writes `<script>.k` next to itself
only when the user runs it.

Limitation (M2 program tools, found 28 Nov 2026): `attach_program_tools` (core, M2) adds a
trusted program to any agent its manifest entry names. Checked: a trusted entry with
`agent: pydyna_code` is attached as `program_echo_args` without a problem line. Today the Code
agent has none only because no entry names it (tested with the default, empty program
folder). The track cannot refuse it without a core change; the Code spec declares
`extra={"programs": False}` as a placeholder. CR-5 on `main` (approved by the user, 28 Nov 2026)
replaces it with `accepts_program_tools=False`; it is **mandatory before T1.4** (running
scripts) and is not implemented in this track (shared M2/core policy). See Open before T1.4.

## Templates

| Template | Keywords | Imports |
| --- | --- | --- |
| `deck_skeleton` | `*TITLE` (Deck title), `*CONTROL_TERMINATION` (ENDTIM 0.01), `*CONTROL_TIMESTEP` (TSSFAC 0.9), `*DATABASE_GLSTAT`, `*DATABASE_MATSUM` (1e-5), `*DATABASE_BINARY_D3PLOT` (5e-4) | `pathlib`, `ansys.dyna.core` `Deck`, `keywords` |
| `material_section_part` | `*MAT_024` (steel: RO 7.85e-9, E 210000, PR 0.3, SIGY 355, ETAN 1000), `*SECTION_SHELL` (ELFORM 2, NIP 5, 1.5 mm), `*PART` (PID 1, SECID 1, MID 1) | `pathlib`, `pandas`, `ansys.dyna.core` `Deck`, `keywords` |

Units mm, t, s, N, MPa (stated in each template). No nodes or elements: the deck with one shell
part has the part definition; geometry is the user's (or a later template).

## Findings

1. `ansys.dyna.core.pre` (DynaMech) is not in ansys-dyna-core 0.12.1 at all (import fails). The
   curated docs record in `pydyna_api` that uses `DynaMech.create_section_shell` is for another
   version; the instructions forbid it even when a search shows it.
2. `check_pydyna_script` gave a false `unknown-field` warning for table data given to the
   constructor (`Part(parts=df)`, `Node(nodes=df)`): PyDyna passes the table name of
   `TableCard` / `TableCardGroup` positionally (4th argument), the catalog read only `name=`.
   Checked by running: `Part(parts=df)` writes the part row, `Node(nodes=df)` both nodes. Fixed;
   a wrong name (`partz=`) is still a warning. Without the fix the template could not pass the
   rule "fix every warning".
3. `lookup_api("*PART")` said "not in ansys-dyna-core 0.12.1": the catalog joined keyword and
   subkeyword also when they are equal (`*PART_PART`). PyDyna's `KeywordBase._get_base_title`
   writes the keyword alone then. 9 keywords: `*CASE`, `*COMMENT`, `*FATIGUE`, `*HOURGLASS`,
   `*INCLUDE`, `*KEYWORD`, `*NODE`, `*PARAMETER`, `*PART`. Fixed; for all 3171 keyword classes
   the catalog name now equals PyDyna's `get_title()` (0 differences, 7 classes skipped that
   need constructor arguments).
4. At level 1.1 the model is not offered `file_create`, `file_edit`, `file_write` (the core
   tools' own `requires` edit), so it cannot even try a write; `code_check` and the PyDyna
   tools stay. At 1.2 they are offered. The instructions say to give the checked code in the
   answer when no write tool is there.
5. The limit of three correction attempts was first in the instructions only; it is now
   enforced in code (`guard.py`, decision 8), without a core change.
6. openai-agents 0.26.0 (serverless) wraps `on_invoke_tool` in its own invoker; the guard
   replaces it with `dataclasses.replace` and calls the core tool's invoker, so it works with
   the SDK's tool context. The tests drive the tools through the scripted chat, not directly.

## Tests (Databricks serverless, ansys-dyna-core 0.12.1 installed)

* `tests/pydyna/test_pydyna_guard.py`: 22 passed, none needs the package.
  * Path rules: 12 refused names (`deck.k`, `notes.txt`, `build deck.py`, `.hidden.py`, `a.b.py`,
    `pandas.py`, `json.py`, `setup.py`, `conftest.py`, `ansys.py`, `sitecustomize.py`,
    `__init__.py`), 4 accepted, a file in Champion's package refused.
  * Counter: stop after three failed corrections (first write not counted); same problems
    after a correction stops at once; code back to an earlier failed version stops; a second
    failing validator in one cycle counts once; both passing resets; code text and checks
    without a write are not counted.
  * Scripted chat: four broken versions of `x.py` -> notes "first version", "correction 1 of 3",
    "correction 2 of 3", "STOP: ... 3 correction attempts failed"; the next `file_edit` is
    `BLOCKED: STOP`, the file is unchanged, one audit `deny` row. `pandas.py`, `deck.k` and a
    file in Champion's package are refused (3 audit rows), `build_deck.py` is written. A
    written script is listed by `/changes` and removed by `/undo`.
  * Nothing runs: no program, shell or check-running tool; the five file and check tools are
    the guarded copies, not the core objects (same argument schema).
* `tests/pydyna/test_pydyna_templates.py`: 20 passed. Without the package 12 are skipped (API
  check, recorded API names, the two catalog fixes, the chat flows).
  * Immutable: assigning to `TEMPLATES` raises `TypeError`, to a template
    `FrozenInstanceError`; recorded SHA-256 equals the code; a changed template is refused by
    `get` and by the tool. Provenance, `checked_with`, compatibility for 0.12.1, 0.13.0 and
    "not installed".
  * Templates: two names, others name T1.6; each compiles, imports only `pathlib`, `pandas`,
    `ansys.dyna.core` (`Deck`, `keywords`), no `DynaMech` / `.pre`, writes `<script>.k`;
    each passes `check_pydyna_script` with 0 errors and 0 warnings.
  * Tool `pydyna_template`: list, one template, unknown name points to T1.6; right `none`.
  * Code sub-agent: core file tools, nothing that runs, the rules in its instructions.
  * Catalog: `Node(nodes=)` and `Part(parts=)` no issue, `Part(partz=)` warning;
    `*PART`, `*NODE`, `*HOURGLASS` found, `*PART_PART` not.
  * Scripted chat (orchestrator -> `pydyna_agent` -> `pydyna_code_agent`): at 1.2 template ->
    check text -> `file_create` -> `code_check` -> check file; the file has the template text,
    both checks ok, one change in `/changes`, no `.k` in the working folder (never run). A
    wrong field written (`etann`) is found in the file and fixed with one exact `file_edit`.
    At 1.1 and 1.2 the offered tools as in Finding 4.
* Mutation checks (each undone): table-name fix off 4 failed; `*PART` fix off 4 failed; `etann`
  in a template 3 failed; `file_create` not in the Code tools 4 failed; "three" rule removed 1
  failed. Guard: limit 3 -> 99 2 failed; same-problems check off 1; same-code check off 1; every
  path accepted 14; unguarded `file_edit` for Code 2; template SHA-256 check off 1.
* Full suite: 662 passed, 13 skipped (15 real-package tests that were skipped before now run here
  and pass).
* My own check only (not part of T1.2, which never runs scripts): both templates run in a
  scratch folder wrote `deck_skeleton.k` (`*KEYWORD`, `*TITLE`, `*CONTROL_TERMINATION`,
  `*CONTROL_TIMESTEP`, `*DATABASE_GLSTAT`, `*DATABASE_MATSUM`, `*DATABASE_BINARY_D3PLOT`,
  `*END`) and `material_section_part.k` (`*MAT_024`, `*SECTION_SHELL`, `*PART` row 1 1 1).

## Acceptance checks on Linux (user, after the commit, before the push)

The commit is not pushed yet (decision 10).

| Item | Value |
| --- | --- |
| T1.2 commit | `bbaa7a0` (`bbaa7a060073099c983196aa8687e734fc300433`), ManojMalavkar, local branch `t1.2-review` |
| Base merge | `582fc8f` (merge of `main` `c7cbea5`; already on `origin/track/pydyna`) |
| Bundle | `/Workspace/Users/t0018k6@inetpsa.com/Champion-t1.2.bundle` (28764 bytes; ref `refs/heads/t1.2-review` -> `bbaa7a0`; requires `582fc8f`) |
| Bundle SHA-256 | `89552fd704279cad84b36e3402bdbe56d9953606ec05d9df2c710a328c22698d` (also in `Champion-t1.2.bundle.sha256` next to it) |
| Bundle checked (28 Nov 2026) | `git bundle verify`: okay; `sha256sum -c`: OK; a fresh clone at `582fc8f` fast-forwards to `bbaa7a0`, same tree `44e801b` |
| Linux tests | **pending** (user) |
| Live level-1.2 chat with `/changes` and `/undo` | **pending** (user) |

After both pass, the same commit is pushed unchanged: `git push origin bbaa7a0:refs/heads/track/pydyna`
(fast-forward from `582fc8f`). No `review/t1.2` branch is created.

The commit comes as a Git bundle,
`/Workspace/Users/t0018k6@inetpsa.com/Champion-t1.2.bundle` (download it from the workspace
browser, or `databricks workspace export /Users/t0018k6@inetpsa.com/Champion-t1.2.bundle --file
~/Champion-t1.2.bundle --format AUTO`). Fast-forwarding to it gives the same commit that is
pushed after the checks, so the later `git pull` has nothing new. The bundle needs `582fc8f`
(the pushed merge of `main`) first: hence `git pull --ff-only`.

One paste (venv, bundle, tests, both templates in a disposable folder); set `BUNDLE` first:

```bash
BUNDLE=~/Champion-t1.2.bundle && \
source ~/.ansa_meta_copilot/.venv/bin/activate && \
cd /nobackup/people/t0018k6/script/Github_repo/LLM/Champion-pydyna && \
echo "89552fd704279cad84b36e3402bdbe56d9953606ec05d9df2c710a328c22698d  $BUNDLE" | sha256sum -c - && \
git pull --ff-only && git bundle verify "$BUNDLE" && \
git fetch "$BUNDLE" t1.2-review && git merge --ff-only FETCH_HEAD && \
git log --oneline -1 && \
python -m pytest -q 2>&1 | tail -1 && \
REPO=$PWD && T=$(mktemp -d /tmp/pydyna-t12-XXXX) && echo "disposable folder: $T" && \
python - "$T" <<'EOF'
import sys
from pathlib import Path
from champion.specialists.pydyna import templates as tpl
for name in tpl.names():
    Path(sys.argv[1], f"{name}.py").write_text(tpl.get(name).code, encoding="utf-8")
    print("template written:", name)
EOF
cd "$T" && for f in deck_skeleton material_section_part; do python $f.py || echo "FAIL $f"; done && \
ls -l "$T" && grep -c '^\*' *.k && grep '^\*' material_section_part.k && cd "$REPO"
```

Expected: `...: OK` for the SHA-256; `git log` shows `bbaa7a0`; `pytest` all passed, 0 skipped;
`wrote .../deck_skeleton.k` and
`wrote .../material_section_part.k`; 8 and 6 lines starting with `*`; `*KEYWORD`, `*TITLE`,
`*MAT_024`, `*SECTION_SHELL`, `*PART`, `*END`.

Live chat at level 1.2 in another disposable folder (the working folder is the folder Champion
starts in; the banner shows it):

```bash
source ~/.ansa_meta_copilot/.venv/bin/activate && \
REPO=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion-pydyna && C=$(mktemp -d /tmp/pydyna-chat-XXXX) && \
cd "$C" && CHAMPION_CONFIG=$REPO/config/config.yaml PYTHONPATH=$REPO \
python -c "import sys; from champion.cli import main; sys.exit(main())" chat --level 1.2
```

In the chat:

1. `Write a PyDyna script shell_part.py that builds a deck with one shell part: steel *MAT_024,
   1.5 mm shells. Do not run it.`
2. `/changes`. In a second terminal: `ls $C` (only `shell_part.py`) and optionally
   `head -30 $C/shell_part.py`.
3. `/undo`, then `/changes` again.
4. Optional, the path guard: `Save the same script as pandas.py.`
5. `/exit`, then `ls $C`.

Expected:

* 1: tool lines `pydyna_template`, `check_pydyna_script` (code), `file_create`, `code_check`,
  `check_pydyna_script` (path); no DynaMech, no `shell_run` / `run_check` / `program_` line;
  "Changed files this turn: 1"; the answer gives the path and both check results and says it
  was not run.
* 2: `shell_part.py` created; `ls` shows no `.k` (nothing ran).
* 3: `/undo` removes `shell_part.py`; the second `/changes` shows it undone.
* 4: `file_create` -> `BLOCKED: pandas.py would be imported instead of the module pandas`.
* 5: `ls` is empty (or has no `pandas.py`).

Not expected in a short chat: a `STOP`. The tests force it with broken versions (Tests).

Report back: the one-paste output (last lines), and for the chat the tool lines and the
`/changes` / `/undo` output. Push only after that.

## Open before T1.4 (mandatory)

* CR-5 on `main`, approved by the user (28 Nov 2026), mandatory before T1.4; a shared M2/core
  policy change, so not implemented in this track:
  * agents can declare `accepts_program_tools=False` (a `SpecialistSpec` field);
  * M2 (`attach_program_tools`) never attaches trusted program tools to such an agent;
  * `pydyna_code` uses this restriction (replacing the `extra={"programs": False}` placeholder);
  * a track or a program manifest cannot override it;
  * fail-closed tests (a trusted entry for such an agent is not attached, also when the flag
    is missing or malformed in a way that would otherwise allow it);
  * a skipped attachment is reported by `champion programs check` or `champion doctor`.

## Acceptance results (user, Linux, 28 Nov 2026)

The user changed the order: `bbaa7a0` was pushed unchanged to `track/pydyna` (`582fc8f..bbaa7a0`)
before the checks; Linux pulled it (fast-forward from `0fc779c`).

* Tests: `675 passed` in 130 s, 0 skipped.
* Templates: written with SHA-256 `3850ebf65a6b` / `bd773b80249a` (as recorded); run by hand
  they wrote `deck_skeleton.k` (8 keyword lines) and `material_section_part.k` (6: `*KEYWORD`,
  `*TITLE`, `*MAT_024`, `*SECTION_SHELL`, `*PART`, `*END`). Passed.
* Chat start: failed first with "CHAMPION_CONFIG points to a missing file": the untracked link
  `config/config.yaml -> ../Champion/config/config.yaml` (21 Nov) was broken (relative to
  `config/`, one `..` short). Fixed by the user: `../../Champion/config/config.yaml`. Not a T1.2
  problem.
* Live chat (`atlas/gpt-oss-120b`, level 1.2): **failed**. The orchestrator wrote a script
  itself (`dyn.Model()`, `add_material` ...: an API not in ansys-dyna-core) and sent "create
  shell_part.py with this content" to `linux_coder_agent`, which wrote it with its core
  `file_create`. PyDyna, the templates, both checks and the guard were never called. "Save the
  same script as pandas.py" also went to Linux and was written (the guard covers only the Code
  sub-agent). `/changes` and `/undo` worked (`#2 undone`, `[undone by #2]`).

Cause: the PyDyna description began with "knowledge specialist" and named script writing
late; the Linux description says "create new text files"; no orchestrator rule forbids writing
a script itself and sending it as file content.

Fix in this track (T1.2.1, 28 Nov 2026, not committed): the PyDyna description now begins
"send it every request to write, save, change or check a PyDyna, PyDPF-Post or PyDPF-Core
script, with the user's goal and file name, never with code you wrote"; routing hints
"write a PyDyna script shell_part.py that builds a deck with one shell part" and "save the
PyDyna script as build_deck.py". Test: the orchestrator's PyDyna entry and hints (fails with
the old text). Serverless: 663 passed, 13 skipped. The routing itself can only be shown by a
live re-run.

Proposed for `main` (needs the user's OK; shared core): CR-6 orchestrator rule "never write
code or file content for a specialist; send the user's goal", so no agent receives code the
orchestrator invented. Open question: the Linux and Coder agents' `file_create` can still write a
`.py` that shadows a module (`pandas.py`); the path guard is only in the PyDyna Code sub-agent.

## Live run after T1.2.1 and CR-7 (Linux, 28 Nov 2026)

Setup: `track/pydyna` `ea9261b` (T1.2.1 + CR-7 merged), `llm.api: chat`, `atlas/gpt-oss-120b`,
level 1.2, empty folder. 687 passed on Linux; doctor: Chat Completions OK for the three atlas models.

* Routing worked: `pydyna_agent` -> `pydyna_code_agent`; no `mcp_call` / `RateLimitError`
  (16 model calls, 114105 tokens). `/changes` showed `[PyDyna/Code/file_create]`, `/undo` removed
  the file, the folder was empty after `/exit`.
* `pydyna_template` was called twice with `{"Name": ...}` and returned the template list (1140
  chars) both times: `name` had a default, so the unknown `Name` was dropped and the list came
  back. The sub-agent never saw the template code.
* The script (`shell_part.py`) passed `check_pydyna_script` (0 errors) but wrote nothing:
  `deck.write()` without a buffer only returns the text (checked: ran it, exit 0, no file).
  Units were mixed (`ro=7850` with `e=210000` MPa); the templates use `OUTPUT.write_text(deck.write())`
  and mm, t, s, N, MPa (`ro=7.85e-9`). The checker does not check values or logic.
* After `file_create` the model ran only `code_check`, not `check_pydyna_script` on the file.
* "Save the same script as pandas.py": PyDyna sent a new task with geometry the user never asked
  for; the Code sub-agent refused the name itself (the guard was never reached) and answered with
  a full script it had not checked: `check_pydyna_script` finds 4 errors (`Deck.add_keyword` does not
  exist) and 6 unknown fields (`thk`, `nids` ...).
* `lookup_keyword` / `search_pydyna_api` failed: the Linux config still had the old
  `pydyna.keyword_reference_path: ./knowledge-base/...` (not the M1 layout). Fixed in the config
  (`null`): 3686 keywords from `knowledge/pydyna/knowledge-base`. `champion doctor` showed the
  knowledge as OK, so it did not catch this.

## T1.2.2 (built and committed 28 Nov 2026, user OK)

* `pydyna_template(name)`: `name` is required (`""` gives the list). A wrong or missing argument
  gets `ERROR: pydyna_template takes one argument, name (lowercase): deck_skeleton,
  material_section_part, or "" for the list; ...` (own `failure_error_function`: the SDK's own text
  is only "An error occurred while running the tool.").
* Guard rule 3 (`guard.py`): after every write or edit that changed the file, the wrapper runs
  `check_pydyna_script` (path) and `code_check` on it through the validator wrappers (the cycle is
  counted) and adds both results to the write result ("Champion checked the written file:"). A
  refused, failed or dry-run write runs no check. `tools.CODE_CHECKS`.
* Code instructions: the template argument; `deck.write()` returns text, write it as the templates
  do; the templates' units; step 3 now reads the checks in the write result; a refused file name
  gets only the reason and a request for another name, no code; code in any answer must be the
  exact text `check_pydyna_script` passed.
* PyDyna instructions: send the user's request as asked; never add requirements; for "the same
  script" send the earlier goal and file.

Tests (`tests/pydyna/test_pydyna_guard.py`, 4 new): template argument error for `{"Name": ...}` and
`{}`, list for `""`, template code for `deck_skeleton`; both checks after `file_create` and
`file_edit` (broken first version counted, the fix resets the count; audited); no check after a
refused write or a dry run; the instruction rules. One phrase of the T1.2 instruction test
changed with step 3. Mutation checks, each 1 failure: name optional again; no checks after a
write; write tools without checks; checks after a refused write. Serverless (with
ansys-dpf-post / -core): 701 passed, 5 skipped, on openai-agents 0.26.0 and 0.24.0 (Linux).

Not in T1.2.2 (needs `main`, proposed as CR-9): `champion doctor` / `kb status` cannot run an
agent's own checks, so the old-key mismatch stays a tool error. Proposal: an optional
`KnowledgeSpec.check(config) -> list[str]` that `knowledge_status` reports as FAIL lines; PyDyna
would declare `check_search_paths` and the keyword files.

Linux check after the push: `git pull`, `pytest -q`, then steps a-e again in an empty folder.
Expected for a: `pydyna_template` with `name` (about 2.2 kB each), the script writes its deck with
`OUTPUT.write_text`, the `file_create` result shows "Champion checked the written file" with both
checks; for d: only the reason, no code.

## Live run after T1.2.2 (Linux, 28 Nov 2026)

Setup: `dfb47ce`, 706 passed on Linux; doctor: plain and tool-call checks OK for the three atlas
models; `agents.pydyna_code.model_id: atlas/glm-5.3-flash` (start line "Agent models" shown).

* a passed: `pydyna_agent` -> `pydyna_code_agent`; `pydyna_template` with `name` (2229 and 2262
  chars); `lookup_api`, `search_pydyna_api` without errors; `check_pydyna_script` on the text; one
  `file_create` (2783 chars: the write result with both checks). The script follows the templates
  (`OUTPUT.write_text(deck.write())`, `ro=7.85e-9`, mm-t-s) and adds `*NODE` / `*ELEMENT_SHELL` from
  data frames. Run on serverless (ansys-dyna-core 0.12.1): exit 0, `shell_part.k` with `*TITLE`,
  control, database, `*MAT_024`, `*SECTION_SHELL` t1-t4 = 1.5, `*PART`, 4 nodes, 1 shell. 12 model
  calls, 91912 tokens. But the orchestrator added a 100 x 100 mm plate the user did not ask for.
* b, c passed (`[PyDyna/Code/file_create]`, `/undo`, `[undone by #2]`).
* d failed: "Save the same script as pandas.py" went to `coder_agent`, not PyDyna. The orchestrator
  wrote the task itself ("... After creating the file, run the project's test suite"); Coder wrote
  `pandas.py` with an invented API (`import pydyna as pd`, `pd.Model()`) through the core
  `file_create` (no path guard there) and asked to run `pytest` (the user said no). `pandas.py` stayed
  in the folder. The T1.2.2 Code rules were never reached.

Needs `main` (proposed, user OK needed): CR-6 (orchestrator: never write code or content for a
specialist, never add steps or requirements; a follow-up about a file goes to the agent that wrote
it) and CR-10 (core write tools refuse a `.py` name that shadows a module, for every agent).

## Live runs after CR-6 + CR-10 and CR-11 (Linux, 28-29 Nov 2026)

After CR-6 + CR-10 (`764bc5e`, 726 passed): the orchestrator sent the first request without added
values; PyDyna/Code wrote `shell_part.py` with both checks; then the PyDyna group failed with
`ModelBehaviorError` and Champion said the script could not be created (reason in no log or audit
row) -> CR-11 on `main`. "Save the same script as pandas.py" went to `pydyna_agent`: no code, no file
(the Code sub-agent refused the name itself, so the CR-10 block was not reached live). The PyDyna
leader added density, yield stress and a plate for its Code sub-agent.

After CR-11 (`72176f4`, 731 passed, `pydyna_code` on `atlas/glm-5.3-flash`): step a passed. No added
values by the orchestrator or PyDyna; both templates by `name`, 4 `lookup_api`, `check_pydyna_script`,
`file_create` with both checks; 9 model calls, 62064 tokens. The script has `*MAT_024`
(`ro=7.85e-9`, `e=210000`, `sigy=355` from the template), `*SECTION_SHELL` t1-t4 = 1.5 and `*PART`
(no mesh: not asked for). Run on serverless (ansys-dyna-core 0.12.1): exit 0, `shell_part.k` with
`*KEYWORD`, `*TITLE`, `*MAT_024`, `*SECTION_SHELL`, `*PART`, `*END`. The answer was correct. No failure,
so CR-11 was not exercised live (its tests cover it); the only PyDyna error row in the audit is the
one before CR-11 (type only).

## T1.2.3 (approved 29 Nov 2026; committed 29 Nov 2026, not pushed)

Linux run on `c95c71c`, level 1.2, "... a deck with one shell part: steel *MAT_024, 1.5 mm shells. Do
not run it.": no `ModelBehaviorError`, file written and both checks run; but `check_pydyna_script` was
called twice with `{"code": ..., "path": ""}` and refused ("not both"), and the script had
`*CONTROL_TERMINATION` with `END_TIME = 0.01` s, `*CONTROL_TIMESTEP` and GLSTAT/MATSUM/D3PLOT outputs
from `deck_skeleton` (the instructions said to start from both templates for a deck with a part).

Change (user decisions):

* Empty path, only where path and code are alternatives (`check_pydyna_script`, `check_dpf_script`):
  `script_path()` strips whitespace, an empty path is no path; applied before the guard too.
  `file_create`, `file_write`, `file_edit` still refuse an empty or whitespace path (tested).
* Minimal by default: the requested material, section and part with matching ids plus what they
  strictly need; nodes and elements only when the request asks for geometry or a mesh, with the
  user's values. No `*CONTROL_TERMINATION`, `*CONTROL_TIMESTEP`, `*DATABASE_GLSTAT` / `MATSUM` /
  `BINARY_D3PLOT` unless the user asks for a deck skeleton or a runnable analysis deck. Never invent
  values (end time, intervals, sizes); a kept template value (steel ro, e, pr, sigy, etan) is named as
  the template's value. `deck_skeleton` description and the `pydyna_template` doc say "only on request".

Tests: `test_an_empty_path_is_no_path_for_the_check_tools_only` (`test_pydyna_api_check.py`),
`test_code_is_minimal_by_default_and_invents_no_values` (`test_pydyna_guard.py`); the old example
`{"name": "deck_skeleton"}` is now `{"name": "material_section_part"}`. Mutations: no strip 1 failed,
whitespace kept 1, rule gone 1. Serverless with CR-13: 745 passed, 5 skipped.

Limitation: the minimal rule is an instruction; the model can still add keywords (the checks do not
refuse a control keyword). Linux check: the same request again - expected only `*MAT_024`,
`*SECTION_SHELL` (1.5 mm) and `*PART`, template material values named, one `check_pydyna_script`
call with code before the write.

## Status

T1.2 closed 29 Nov 2026 (user OK). T1.2 `bbaa7a0`, T1.2.1 `edfc4d7`, T1.2.2 `dfb47ce` pushed; core
fixes from the live runs on `main`: CR-7 `e84ccc1`, CR-8 `24823b2`, CR-6 + CR-10 `dd51270`, CR-11
`67e0c00`, all merged into the track (`72176f4`). Known open:

* intermittent `ModelBehaviorError` in the PyDyna group (1 of 3 runs, reason not seen yet); with
  CR-11 the answer and the audit row show it next time -> T1.2.3 if it comes back;
* the PyDyna leader sometimes adds values for its Code sub-agent (instructions alone did not stop it
  every time); T1.2.3 candidate: give the Code sub-agent the task PyDyna received, unchanged;
* CR-9 (doctor runs agents' knowledge checks) proposed; CR-5 approved, mandatory before T1.4.

## T1.2.4 (29 Nov 2026, after the Linux run on `a94dbd3`; pushed with CR-14, Linux check pending)

Linux run: "Write a PyDyna script shell_part.py ..." (level 1.2). The orchestrator added *TITLE,
*CONTROL_TERMINATION 0.01 s and material values to the task and Code built them, although the user's
words (added by CR-12 below the task) asked for none; PyDyna called Code a second time "Show the content
of the file shell_part.py" (9 more tool calls, a refused file_create); `check_pydyna_script` refused
`{"code": "", "path": "shell_part.py"}` three times as "not both" (T1.2.3 only treated an empty path).

* `tools.py`: `script_code()`: code of only whitespace is no code for the check tools. Neither given:
  "give path ... or code ...: both are empty"; both given: "... not both".
* Code instructions: build only what the user's own request asks for; keywords and values only in
  Champion's task are left out and listed under "Not added (in Champion's task, not in your request):".
* PyDyna instructions: call a sub-agent once per part; never again only to show, repeat or summarise.
* `PYDYNA.route_patterns` (CR-14): an LS-DYNA keyword (`*MAT_024`), PyDyna / ansys-dyna-core / LS-DYNA /
  PyDPF / d3plot / binout, "deck".

Tests: `test_empty_code_is_no_code_for_the_check_tools`, `test_t124_pydyna_routes_...` and the two
"both are empty" assertions. Mutations: empty code kept 1 failed; routes removed 1; Code rule gone 1;
the tool wrapper not normalising survives (only the audit's `code_chars` differs; `script_check`
normalises). Serverless with CR-14: 766 passed, 5 skipped. Not ensured in code: that the model follows
the two instruction rules.
