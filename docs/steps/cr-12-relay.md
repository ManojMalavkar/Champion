# CR-12: the user's words reach the specialists; one sub-agent answer goes up unchanged

Branch `main`, built 29 Nov 2026 on `817a43f`. Committed and pushed 29 Nov 2026 (user OK), merged into
`track/pydyna`. Linux check done (see the end); the last layer is CR-13.

## Why

Three Linux runs (28-29 Nov 2026) where instructions did not stop a relaying layer:

* "one shell part": the orchestrator, then the PyDyna leader added a plate, density and yield stress.
* "Show the fields of *MAT_024 with their units and source.": the orchestrator sent "... the source
  (e.g., LS-DYNA manual)"; PyDyna sent its Keyword sub-agent only `*MAT_024`. Keyword alone answered
  correctly (alias, "PyDyna codegen schema; curated reference", units only for `RO`, `E`, `SIGY`,
  others "not in the data"); the chat showed "LS-Dyna Manual" for every field and MPa from memory.

## Change

* `ChampionRuntime.ask` keeps the user's message, without pending notes, in
  `ChampionContext.user_request` and clears `ChampionContext.relay`.
* The specialist wrapper (`build_specialist_tool`) adds below the orchestrator's `input`:
  "The user's request, word for word (the task above is a summary of it; where they differ, follow
  these words and add nothing):" and the message in `"""` (at most `VERBATIM_CHARS` = 4000; nothing
  when there is no message or it equals the task).
* A sub-agent gets the same block with the exact task its group received ("The task PyDyna received
  from Champion"), which already holds the user's words.
* `single_answer`: a group without own tools that called exactly one sub-agent returns that answer
  unchanged plus "[PyDyna/Keyword's answer, passed on unchanged by PyDyna]". Not for a failed or
  declined group and not after two or more sub-agent calls (then the group combines).
* Rules: the orchestrator copies tables, values, units and sources and keeps a "passed on unchanged"
  answer as it is; groups are told that Champion adds their task and passes a single answer on.
* The chat line still shows the orchestrator's own `input`; the audit keeps its arguments.

## Tests

`tests/test_cr12_relay.py` (7): the specialist gets the user's words; the sub-agent gets the group's
task with them; a single answer replaces the group's rewrite ("LS-Dyna Manual" gone); two calls keep
the group's answer; no block without a message or when equal, 4000-char cut; failed and declined
groups unchanged; `ask` records the words without notes; rules. `tests/test_specialists.py`: the
isolation test now checks one message (task plus the current user message, no history). Mutations:
no verbatim (2 failed), no pass-through (1), pass-through after two calls (1), notes in the request (1).

Serverless: `main` 536 passed (openai-agents 0.24.0 and 0.26.0); applied on `track/pydyna` `f484fcb`:
735 passed, 5 skipped.

## Linux check after the push

`git pull` on the track (merge of `main`), `pytest -q` (expect 740 passed), then at level 1.1:
"Show the fields of *MAT_024 with their units and source." Expected: the Keyword table with the alias,
"PyDyna codegen schema, curated reference" and "not in the data" units, marked "passed on unchanged
 by PyDyna" in the specialist result, copied by Champion. Then step a of T1.2 again (no added plate).

## Linux check (29 Nov 2026, `c95c71c`, 740 passed)

* `*MAT_024` question: `pydyna_agent` and `pydyna_keyword_agent` got the user's words unchanged;
  Keyword called `lookup_keyword` once (7768 chars) and answered 2224 chars; PyDyna returned 2282 chars
  (the answer plus the note): passed on unchanged. Champion's final reply rewrote it ("not in the data"
  -> "-" with a false note, a source per field, alias dropped) -> CR-13.
* `shell_part.py`: the orchestrator added no values; PyDyna added only "Provide the full script
  content."; the Code sub-agent added `*CONTROL_TERMINATION` 0.01 s, `*CONTROL_TIMESTEP` and the
  outputs from `deck_skeleton` -> T1.2.3 on the track.
