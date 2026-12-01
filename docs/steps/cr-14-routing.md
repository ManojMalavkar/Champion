# CR-14: say when no tool was used; route keyword and script requests first

Branch `main`, built 29 Nov 2026 on `1b51e1b`. Committed and pushed 29 Nov 2026 (user OK), merged into
`track/pydyna` with T1.2.4; Linux check pending.

## Why

Linux runs 29 Nov 2026 (`a94dbd3`): "Show the fields of *MAT_024 with their units and source." was
answered twice with `1 model call(s)` and no specialist: an invented table ("Aluminum-Extrusion
Multi-Yield", SIGY2, FAIL_STRENGTH, SI Pa units, "LS-Dyna Keyword Manual"). The orchestrator prompt
did not change since `c95c71c`, where the same question went to PyDyna; the model sometimes skips the
tool. CR-13 cannot help when no specialist is called. The reply did not show that it came from memory.

## Change

* **Label (always):** a turn with no tool call at all ends with the fixed line
  "(Champion answered from the model's own knowledge: no specialist or tool was used.)"
  (`orchestrator.NO_TOOL_NOTE`, added in `ChampionRuntime.ask`).
* **Forced first call:** `SpecialistSpec.route_patterns` (tuple of regular expressions, `re.search`
  on the user's message, only on a top-level specialist; `check_spec` refuses a non-tuple, an empty
  or invalid pattern and patterns on a sub-agent). When the message matches, `ChampionRuntime.routed_agent`
  runs the turn with a clone of the orchestrator whose `tool_choice` is that specialist's tool
  ("required" when several match). Only tools offered at the current level count. The SDK resets
  `tool_choice` after the first tool call (`reset_tool_choice=True`), so the orchestrator still writes
  the final reply (or CR-13's verbatim relay applies). The session's agent itself is unchanged.
* **Switch:** `orchestration.route_first_call: true` (default). `false`: the model decides, the label
  still shows. Use `false` if the LLM server rejects a named `tool_choice`.
* With the Chat Completions API the SDK sends `{"type": "function", "function": {"name": ...}}`
  (checked with the SDK converter, openai-agents 0.24.0).

## Tests

`tests/test_cr14_routing.py` (9): label on a no-tool turn and not on a tool turn; a matching message
forces the specialist on the first call only (second call `None`); no match leaves it to the model;
two matches give "required"; the switch off; only offered tools; the pattern on the Linux messages
(also: `**bold**`, lower-case star, "list the folder" do not match); `check_spec` refusals.
`tests/fake_model.py` records `tool_choice`. `tests/test_memory_m6.py`: three no-tool replies now end
with the label. Mutations (each fails tests): no label 2 failed; routing ignored 2; no reset 1; level
ignored 1; several -> first 2; switch ignored 1; no pattern check 1. Serverless: `main` 563 passed.

## Limitations

* Patterns are words, not meaning: a PyDyna pattern also sends "deck" questions that are not about
  LS-DYNA to PyDyna first; a request without a pattern word can still be answered from memory (then
  the label says so).
* Forcing makes the orchestrator call the specialist; what it writes in `input` is still the model's.
  CR-12 adds the user's words below it.

## Linux check

`git pull`, `python -m pytest -q`. In the chat at level 1.1: "Show the fields of *MAT_024 with their
units and source." Expected: `-> pydyna_agent(...)` as the first call, then CR-13's header line and the
Keyword table. "hello" ends with the label line.
