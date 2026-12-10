# CR-24 AM5 round-1 fixes (9 Dec 2026)

Findings from the Linux AM5 round 1 (PLAN.md "AM5 round 1"); each fix is a separate commit with tests that fail
without it.

## CR-24.1 Approval answers and whole error lines
* `make_approver`: y / yes approve; n / no / empty (default) refuse; anything else (e.g. "\x1b[Cy", an arrow key
  then y) prints "... is not a valid answer: type y (yes) or n (no)" and asks again, at most 3 prompts, then no.
  EOF / Ctrl-C = no. Typed-ahead input is still discarded.
* `format_event`: an ERROR / BLOCKED / STOPPED tool line shows the whole first line and "[+N more chars]"
  instead of a cut at 160 characters (round 1 showed "passed on unchanged by" without the group name).
* Tests `tests/test_cr24_1_approval_input.py` (4); 3 fail on the old code (checked).

## CR-24.2 A confirmation keeps its task; it never overrides a reviewer refusal
* `champion/core/requests.py`: `is_confirmation` (at most 20 words, no file name, yes-like start or "meant / wanted
  to say yes", "typo ... yes"); `begin_turn` keeps `context.task_request` and the script-run count (CR-23.6) on a
  confirmation, a new request resets both; `request_words` = this turn's words + the confirmed request word for word.
* The specialists (CR-12 block) and the script reviewer get `request_words`.
* Reviewer refusals are kept for the session per (tool, script SHA-256, task, Champion's facts); the same script for
  the same task is refused again without a new review or prompt ("A confirmation does not override a reviewer
  refusal"). A failed reviewer call (no verdict) is not kept.
* Tests `tests/test_cr24_2_confirmation.py` (15); with the old scripts.py 2 fail (checked). `test_cr23_6` updated
  (the reset moved to begin_turn).

## CR-24.3 Model scripts run on Model; Code does not read model files
* Routes: `MODEL_SCRIPT` (`model_<name>.py`); a run request naming one goes to Model (`MODEL_RUN_ROUTE`); the Code
  and DPF-Core routes exclude it. Other runs keep their routes.
* `run_pydyna_script` refuses a script that reads `model_files.json` before any review or prompt ("runs only with
  run_model_script on the Model sub-agent").
* Code's `filesystem_read` (`CODE_READ`) refuses `.k .key .dyn .inc` files outside the script run folders, audited
  as a block; scripts and decks written by Champion's own runs stay readable.
* Instructions: Model names scripts `model_*.py` and runs an existing one when asked; PyDyna sends every model_*.py
  run to Model and never model analysis to Code; Code says so and stops.
* The original request on follow-ups: CR-24.2 (confirmations) and CR-23.7 (model notes).
* Tests `tests/pydyna/test_cr24_3_model_routing.py` (7); with the routes, the read block and the refusal removed,
  5 fail (checked).

## CR-24.4 Activity limits per message
* `champion/core/limits.py`; settings (config.example.yaml): `orchestration.max_specialist_calls` (12),
  `orchestration.max_turn_tokens` (300000), `orchestration.prevent_repeated_action` (true, was unused). Separate
  from `execution.scripts.max_runs_per_task` (3).
* Repeated refused call (guard.py, every tool): the key is agent + tool + arguments + access + size/time of every
  file named. The second identical call after a BLOCKED / ERROR / "Not run" result is not run ("STOPPED: this exact
  ... call was refused before"); the third ends the turn. Not counted: specialist failures (CR-22), audit-lock waits.
* Every model call's tokens are counted (orchestrator and nested runs); a nested run stops before its next model
  call when the limit is used up (TurnLimitReached -> "STOPPED: ..."); a specialist call over either limit is
  refused. `context.turn_stop` then ends every agent's run with "Champion stopped this turn: <which limit, how
  much> ... raise the limit in config.yaml"; counts restart with each message.
* `run_model_script` & co. put the requested inputs in the call record (`requested_inputs`).
* Tests `tests/test_cr24_4_activity_limits.py` (8); with the old guard / orchestrator / hooks 4 fail (checked).

## CR-24.5 Large models: previews, not file reads
* `model_preview(path, keyword, lines)` (read right, access-checked): Champion reads the file once and returns its
  size, line count, keyword counts (top 60) and at most 60 lines of 120 characters - the start of the file or the
  first block of one keyword. Output stays under 6000 characters for any file size (57 MB test deck: bounded,
  one pass).
* Model's `filesystem_read` (`MODEL_READ`) refuses `.k .key .dyn .inc` outside run folders and points to
  model_preview; Model still reads its own scripts. The whole model is read only by the sandboxed script (M3,
  bound inputs, CR-23.9 read allow-list).
* Instructions step 3: look at the model only with model_preview; never read whole model files.
* Tests `tests/pydyna/test_cr24_5_model_preview.py` (4); with Model's old tools 1 fails (checked);
  `test_pydyna_tools` lists the new tool (intended).

## CR-24.6 AM5 evidence
* `tests/acceptance/am5.py` hints read every record shape: dicts with any id key (id, mid, material_id, ...),
  keywords with or without "*", relative or absolute files, `[id, keyword, file]` rows, `{"<id>": {...}}` maps;
  they report exact matches and "right id and file" separately (a dropped `_TITLE` shows as 5/6 exact, 6/6 place).
* Times: `--since` is local time unless it has an offset or Z; run start times (epoch) and audit rows (UTC ISO)
  are compared as times; the audit table shows the reason column and says UTC.
* Champion's NOT READ lines keep the whole reason (up to 600 characters, cut at a word with " ...") - round 1
  cut it at 200 ("gives everything el"). Tool error lines show whole lines (CR-24.1).
* Tests `tests/pydyna/test_cr24_6_evidence.py` (6); with the old kit and model_run.py 6 fail (checked).

## CR-24.7 The _TITLE rule
Round 1's second materials script (model_extract_materials.py, never run) skipped every `*..._TITLE` keyword
block, so material 2 (`*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE`) would have been lost. Model's rule now says the
keyword still counts, with its full name, and its first card follows the title line. Instruction text only;
whether generated scripts follow it is checked by AM5 round 2 (Q1). Test in test_cr24_5_model_preview.py.

## CR-24.8 Method choice: tool first, script when needed (user decision 10 Dec 2026)
The goal is the engineering answer, not a script. Model's instructions: prefer a reliable tool Champion has
(model_files answers the include hierarchy and missing / not authorized includes - answer from it, no script, no
run); then a validated library script when Champion offers one (none yet: the library is a later T1.5a step);
write a new script only when no tool answers. Answers then come from result.json or the model_files result.
Tests `tests/pydyna/test_cr24_8_method_choice.py` (2; 1 fails on the old text, checked); the M0 instruction test
follows the new wording. Suite 1346 passed, 7 skipped (a first run had the known TUI flake T9-FIX-1,
test_tui_approval_no_ends_turn..., which passed 4 of 4 alone and in the second full run).
