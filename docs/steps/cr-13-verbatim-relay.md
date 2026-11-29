# CR-13: structured verbatim relay

Branch `main`, built 29 Nov 2026 on `0af1899` (user approval). Committed 29 Nov 2026; not pushed.

## Why

Linux run after CR-12 (`c95c71c`): the Keyword answer for `*MAT_024` reached Champion unchanged, but
Champion's own final reply rewrote it: "not in the data" became "-" with the false note "the official
LS-DYNA documentation does not assign a unit", every field got its own source, the alias was dropped.

## Change

* Every top-level specialist call adds a structured entry to `ChampionContext.turn_results`:
  `tool`, `agent`, `response_mode` (`"verbatim"` or `"synthesis"`), `content`.
* `single_answer` (CR-12) returns the result text and, for a group that called exactly one
  sub-agent, `{"agent", "content"}`; that call gets `response_mode="verbatim"` and the sub-agent's
  answer as `content`. Not for an answer starting with `ERROR:` or `BLOCKED:` (Champion explains
  those), not for a failed or declined group, not after two or more sub-agent calls.
* The mode is never read from text: the "passed on unchanged" note in a result does nothing.
* `ChampionRuntime.ask` -> `verbatim_reply(context, called_tools, changes_before)`: when the turn's
  only tool call was that specialist, its mode is "verbatim", no file was changed in the turn and no
  approval was declined, the reply is
  `<agent> answered (shown exactly as returned; Champion did not rewrite it):` + newline + the content
  byte for byte. Otherwise Champion's own reply as before.

## Tests

`tests/test_cr13_verbatim.py` (8): byte for byte ("not in the data" three times, record-level
sources, alias, table separator, field order, trailing whitespace, an en dash); the marker text alone
-> synthesis; two specialists; a group with two sub-agent answers; a file change in the turn; a "no"
(the decline notice); a BLOCKED sub-agent answer; `verbatim_reply` unit (own tool + specialist, wrong
tool, declined, synthesis). Updated: `tests/test_parallel_enablers.py` (the M0 group test now shows
Alpha's answer verbatim), `tests/test_cr12_relay.py` (pair from `single_answer`).

Mutations: mode ignored 5 failed; any number of calls 1; changes ignored 2; "no" ignored 1; errors
verbatim 2; runtime off 2. Serverless: `main` 544 passed (openai-agents 0.24.0 and 0.26.0).

## Limitations

* The orchestrator still makes its final model call; its text is not shown but stays in the session
  history, so the next turn's model sees its own version.
* The chat renders the content as Markdown (Rich); the text is byte-identical, the layout is Rich's.
* Code answers that wrote a file go through Champion's synthesis (a file change needs its notes).

## Linux check

`git pull` on the track, `pytest -q` (expect 750 passed), level 1.1: "Show the fields of *MAT_024 with
their units and source." Expected: the header line "PyDyna/Keyword answered (shown exactly as
returned; Champion did not rewrite it):" and Keyword's table with the alias, the record's sources and
"not in the data".

## CR-13.1 (29 Nov 2026): plain text for a verbatim reply; stop_at_tools

Linux run (`903bb26`, orchestrator `atlas/qwen3.8-27b`): "*MAT_024" went PyDyna -> Keyword and the
relay showed Keyword's answer unchanged, but the chat printed it through the Markdown renderer, which
joins single line breaks: the header and all CSV rows became one paragraph. The Keyword model also chose
CSV and left out the alias line.

* `TurnResult.verbatim` is True when `verbatim_reply` gave the text. `chat.answer` then writes a
  `champion>` line and the text as it is (no Markdown, no Rich markup); Champion's own replies still
  use the Markdown printer.
* `SpecialistSpec.stop_at_tools`: tool names of the agent's own tools. A successful call ends the
  agent's turn and the result is its answer byte for byte (SDK `tool_use_behavior`); a result that is
  empty or starts with "ERROR:" / "BLOCKED:" goes back to the model; a "no" at the approval prompt still
  ends the turn first. `check_spec` refuses a non-tuple and names that are not the agent's tools.
  Together with CR-12 (single sub-agent answer passed on) and CR-13 this lets a track show text built in
  code to the user unchanged (T1.1.2: Keyword's fields table).

Tests `tests/test_cr13_1_plain.py` (5): stop result is the answer and the model is called once; an
ERROR goes back to the model; plain print with every line; Champion's own reply still Markdown;
`check_spec` refusals. Mutations: verbatim via Markdown 2 failed, stop ignored 2, errors stop 1, flag
never set 3, no check 1. Serverless `main` 568 passed.

Limitation: a terminal narrower than the table wraps its lines (no Markdown table layout any more).
