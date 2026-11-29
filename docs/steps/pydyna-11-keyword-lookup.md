# T1.1.1: keyword answers from the data

Track `track/pydyna`, built 29 Nov 2026 on `d00c566`. Committed and pushed 29 Nov 2026 (user OK);
Linux check pending.

## Why

T1.1 acceptance chat on Linux (29 Nov 2026, `72176f4`, level 1.1): "Show the fields of *MAT_024 with
their units and source."

* The config was right: keyword folder `knowledge/pydyna/knowledge-base`, 3686 records, `*MAT_024`
  found. The `lookup_keyword` error of 28 Nov 10:40 came from an older config.
* Routing PyDyna -> Keyword -> `lookup_keyword` (6958 chars, twice) and `lookup_api`.
* Compared with the record: every field, `required` and the defaults were right; units of `RO`, `E`,
  `SIGY` right. But `ETAN` and `ES1-ES8` got MPa (not in the record: the model's memory); the alias
  `*MAT_PIECEWISE_LINEAR_PLASTICITY` and the record's sources were not named. `TITLE` came from
  `lookup_api` (option of `kwd.Mat024`), not invented.
* The orchestrator rewrote "source" as "user input, derived, default" (CR-6 topic, not changed here).

The shared rule "never invent ... units" was already there; a missing `unit` key left room for the
model to fill in.

## Change

* `tools.lookup`: every field without a unit gets `"unit": "not in the data"` (`NO_UNIT`) in the
  result; the stored record and `validate_keyword_params` are unchanged.
* Keyword instructions: start with the keyword, its aliases and the record's sources by name; units only
  from `lookup_keyword` ("not in the data" is copied, never a unit from memory or from `lookup_api`);
  fields only in `lookup_api` (TITLE option) are marked "(PyDyna API)".

## Tests

`tests/pydyna/test_pydyna_tools.py`: 2 new (missing unit says so, stored record unchanged; instruction
text). Mutation without the fill: 1 failed. Serverless (openai-agents 0.24.0, ansys-dyna-core 0.12.1,
DPF): 728 passed, 5 skipped.

## Linux check after the push

`git pull`, `pytest -q` (expect 733 passed), then the same level-1.1 question. Expected: the alias and
"sources: PyDyna codegen schema, curated reference" at the start; units only for `RO`, `E`, `SIGY`,
all others "not in the data"; `TITLE` marked "(PyDyna API)" if listed. Then tick T1.1.

## Linux check (29 Nov 2026)

`f484fcb`: 733 passed. Chat: failed end to end - every field "LS-Dyna Manual", MPa for `ETAN` and
`ES1-ES8`. The orchestrator sent "... the source (e.g., LS-DYNA manual)"; PyDyna sent Keyword only
`*MAT_024`. Keyword alone (same model, `build_specialist_agent(KEYWORD, ...)`, input `*MAT_024`):
alias, "PyDyna codegen schema; curated reference", units only for `RO`, `E`, `SIGY`, all others "not in
the data", defaults right, no `TITLE`. So T1.1.1 works; the relaying layers rewrote it -> CR-12 on
`main`. T1.1 stays open until the chat passes.

After CR-12 (`c95c71c`, 740 passed): the user's words reached PyDyna and Keyword unchanged; Keyword
(one `lookup_keyword` call) answered 2224 chars and PyDyna passed it on unchanged (2282 chars). The
chat still failed at Champion's own reply: "not in the data" shown as "–" with the false note "the
official LS-DYNA documentation does not assign a unit", a source per field, alias dropped; units for
`RO`, `E`, `SIGY` right, no invented MPa. -> CR-13 on `main` (structured verbatim relay).

Data gap (not in this step): the curated reference has units for only 3 of 30 `*MAT_024` fields
(`ETAN`, `ES1-ES8` MPa; `TDEL` time; `C` 1/time are missing).

## T1.1.2 (29 Nov 2026): the fields table is built in code

Linux run (`903bb26`, qwen orchestrator): routing and CR-13 worked; the Keyword model answered in CSV
and without "Aliases: *MAT_PIECEWISE_LINEAR_PLASTICITY"; the terminal joined the lines (-> CR-13.1).

* New tool `keyword_fields(keyword_name)` (policy right none, no approval): `fields_table()` takes the
  same record as `lookup_keyword` and writes, in this order: `Keyword:`, `Aliases:` ("none in the data"
  if empty), `Asked as:` (only for an alias), `Category:`, `Description:`, `Sources (whole record):`,
  then an aligned table Field | Card | Type | Default | Unit | Limits | Required | Meaning in the
  record's field order (unit "not in the data" when the record has none), then a fixed note.
* `KEYWORD.stop_at_tools = ("keyword_fields",)` (CR-13.1): the table is Keyword's answer byte for
  byte; PyDyna passes a single answer on (CR-12) and Champion shows it under the CR-13 header as plain
  text. Keyword's instructions: a request for the fields, cards or units of one named keyword ->
  call keyword_fields once.

Tests `tests/pydyna/test_pydyna_keyword_fields.py` (4): lines and rows on the fixture (order, curated
units, "not in the data", limits, aligned); alias and unknown keyword; stop, policy entry and
instruction; end to end with the real PyDyna specs: the user's lines are the header plus
`fields_table()` exactly, the Keyword model is called once, the orchestrator's "REWRITE" never shows.
Mutations: no stop 2 failed, alias line dropped 1, missing unit as "-" 1, rows not aligned 1,
instruction gone 1. Serverless track 775 passed, 5 skipped.

Not ensured: that the model calls keyword_fields (and not lookup_keyword) for such a request; the
fields a record lacks (for example C, P, EPS1-8 in the fixture) are only in lookup_api's cards.

## T1.1.2.1 (29 Nov 2026): the fields table always fits the output limit

Linux run (`41598b0`): Keyword called `keyword_fields`, but the real `*MAT_024` table had more than
12000 characters (every row padded to the longest schema description) and `run_guarded` cut it at
`execution.max_output_chars` (12000). PyDyna then asked Keyword again ("*MAT_024 continue"), got a second,
model-written answer, and Champion rewrote both (with defaults "from my own knowledge"; LCSS/LCSR
"-1.0 s" is wrong). The orchestrator's task also called *MAT_024 "MAT_PLASTIC_KINEMATIC" (that is
*MAT_003) -> CR-15.

* A meaning is cut to 60 characters, the keyword description to 200, both ending with "..."; the
  closing note says so and that lookup_keyword has the full text.
* Still longer than `execution.max_output_chars`: the Meaning column is left out (the note says so).
  Even that too long: a ToolError (never a cut table); an ERROR result is not a stop (CR-13.1), so
  Keyword falls back to lookup_keyword.

Tests (2 new): 36 fields with 300-character meanings give 5634 characters, every row present, every
meaning <= 60 and ending "..."; limit just under the full table drops Meaning (36 rows kept); limit 500 is
an error. Mutations: no cut 1 failed, no fallback 1, cut table instead of error 1.

## T1.1.3 (29 Nov 2026): a fields question is answered with no model (CR-15)

Linux run (`a3d1bc6`): Keyword (gpt-oss-120b) chose `lookup_keyword` and wrote CSV (6 model calls);
the rule "call keyword_fields" is not followed reliably and tool_choice is ignored by the server.

* `tools.fields_request(message)`: exactly one keyword named with `*` (any case), one of the words
  fields / cards / units / parameters, and none of the words of other requests (write, create, build,
  make, generate, script, code, python, deck, check, validate, verify, compare, which, recommend,
  choose, value(s), set, change, edit, explain, why, how, difference) -> `{"keyword_name": "*NAME"}`.
* `KEYWORD.direct_answers = (DirectAnswer(tool="keyword_fields", match=fields_request),)`: Champion runs
  `keyword_fields` itself; the user sees "PyDyna/Keyword answered directly with keyword_fields (...
  no model was used):" and the table from `fields_table()`; 0 model calls. An unknown keyword
  (ToolError) goes to the models as before.

Tests (in `test_pydyna_keyword_fields.py`): 5 messages that match, 11 that do not (each rule has one
that only it rejects); end to end with the real PyDyna specs: no model call, tool line, header + table,
"0 model call(s)", audit row PyDyna/Keyword. The T1.1.2 model-path test now switches direct answers off.
Mutations: no direct answer 1 failed, other words ignored 1, several keywords 1, no fields word needed 1.
Serverless track 805 passed, 5 skipped.

## Linux acceptance (29 Nov 2026, `21105a1`): T1.1 done

Suites: `main` 579 passed, track 810 passed. Level 1.1, orchestrator `atlas/qwen3.8-27b`:
"Show the fields of *MAT_024 with their units and source." -> one line
`[PyDyna/Keyword] -> keyword_fields({"keyword_name": "*MAT_024"})` (5093 characters, 4.41 s), the header
"PyDyna/Keyword answered directly with keyword_fields (Champion ran the tool on your message; no model
was used):", `Aliases: *MAT_PIECEWISE_LINEAR_PLASTICITY`, the record's sources and an aligned table of
all 30 fields (RO tonne/mm^3, E and SIGY MPa, PR 0.0 .. 0.5, every other unit "not in the data");
`[0 tokens, 0 model call(s)]`.

Data note (knowledge base, not code): the EPS7 meaning reads "optiona l if SIGY ..." in the curated
reference. Still to try: "Explain *MAT_024." must go to the models (no fields word).
