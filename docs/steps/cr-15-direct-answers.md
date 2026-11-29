# CR-15: direct answers (no model call)

Date: 29 Nov 2026. Branch `main`. Asked by the user after the Linux run on `a3d1bc6`.

## Why

"Show the fields of *MAT_024 with their units and source." took 6 model calls. The Keyword model
(`atlas/gpt-oss-120b`) chose `lookup_keyword` and wrote CSV, although its rule says `keyword_fields`
(the table built in code, T1.1.2). The server ignores `tool_choice` for that model (CR-14 diagnosis),
so no setting can force the choice. The orchestrator also rewrote the task each time ("MAT_ADD_EROSION",
"MAT_PLASTIC_KINEMATIC", "... WITH KINEMATIC HARDENING").

## What

* `champion/specialists/base.py`: `DirectAnswer(tool, match)`; `SpecialistSpec.direct_answers`.
  `match(user_message)` returns the tool's arguments (a dict) or None.
* `champion/specialists/registry.py`: `check_spec` refuses a non-tuple, a tool that is not the agent's
  own, a match that is not callable.
* `champion/agents/orchestrator.py`: `direct_entries()` (every direct answer of the specialists and
  their sub-agents, with the agent name such as PyDyna/Keyword), `direct_choice()` (exactly one match of
  an offered specialist whose tool is offered too; a matcher that raises never answers), `DIRECT_HEADER`,
  `DIRECT_FAILED`. `build_orchestrator` sets `agent.champion_direct`.
* `champion/core/runtime.py`: `ChampionRuntime.direct_answer()` runs before any model call in `ask()`:
  Champion invokes the tool itself (`on_invoke_tool`, so the tool's guard, policy check, audit row and
  memory entry are as for any call, with the sub-agent's name). The reply is
  "<agent> answered directly with <tool> (Champion ran the tool on your message; no model was used):"
  and the result, printed as plain text (`verbatim`, CR-13.1); 0 model calls. The user message and the
  reply go into the session, so the next turn sees them.
  A result that is empty, "ERROR:", "BLOCKED:" or the SDK's "An error occurred while running the tool"
  (an exception in the tool), no match or several matches: the models answer as before.
* `champion/core/hooks.py`: `direct_call()` / `direct_result()`: the usual tool lines.
* `orchestration.direct_answers: true` (config; false: always the models).

## Tests

`tests/test_cr15_direct.py` (11): answered with no model call, tool lines and audit row; in the
conversation for the next turn; chat prints plain text and "0 model call(s)"; no match (3 messages);
ERROR result and exception go to the models; several matches, switch off, tool not offered; broken
matcher; `check_spec` refusals. Mutations (10, all caught): direct never used, not in session, errors
answer, SDK error answers, several -> first, switch ignored, tool offer ignored, no check, not plain,
no tool lines. Serverless `main` 579 passed.

## Not covered

Only what a track's matcher recognises; anything else still goes to the models (and CR-14 routing).
