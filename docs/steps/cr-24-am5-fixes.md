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
