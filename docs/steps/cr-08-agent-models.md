# CR-8: `agents.<name>.model_id` - a model per specialist or sub-agent

Shared core change on `main` (T7 Core), asked for by the user. Built 28 Nov 2026 on top of CR-7.

## Why

The user's atlas server offers `atlas/gpt-oss-120b`, `atlas/qwen3.8-27b` and `atlas/glm-5.3-flash`.
The user wants one model for the chat and another for coding. Before CR-8 every agent used
`llm.model_id` (the runtime built one model object and gave it to all of them); `llm.model_ids`
is only a fallback list (not used at runtime yet).

## Change

* `agents.<name>.model_id` (`core/config.py`): an agent's own model. `<name>` is the agent's config
  name, the same as for `agents.<name>.enabled`: `coder`, `linux_coder`, a group (`pydyna`) or a
  sub-agent (`pydyna_code`). The key is optional; an empty or non-text value is refused.
* Which model an agent uses (`agent_model_id`): its own `model_id`, else its group's, else
  `llm.model_id`. The orchestrator and memory summaries always use `llm.model_id`.
* `build_orchestrator(..., models=...)` (`agents/orchestrator.py`): an optional resolver gives each
  specialist and sub-agent its model. Without it, every agent gets the one model as before (tests
  and tracks that build agents directly are unchanged).
* Runtime (`core/runtime.py`): `build_model(config, client, model_id)`; one model object per model ID,
  all on the same client (`llm.base_url`, the key, `llm.verify_tls`) and with the same `llm.api`.
  `runtime.agent_models` lists the agents that do not use `llm.model_id`.
* Fail closed: an `agents.<name>.model_id` for a name that is no registered agent or sub-agent (also a
  switched-off one) stops Champion at start:
  `agents.linux_coderr.model_id: there is no agent 'linux_coderr' (agents: ...); fix or remove it in config.yaml`.
  The check also runs when a model is given to the runtime (tests).
* Shown: chat start line `Agent models: pydyna_code_agent atlas/glm-5.3-flash; all other agents:
  atlas/gpt-oss-120b.`; `session_info` field `agent_models`; `champion doctor` line "Agent models".
* `champion doctor --online`: every model is checked (`llm.model_id`, `llm.model_ids`, the agent
  models, each once), and a new tool-call check per model: one request with a test tool `ping`
  (never run) through the API the chat uses. OK: a tool call came back. WARN: answered without a
  tool call, or (Responses API) the call came back as an `mcp_call` item, with the hint
  `set llm.api: chat (CR-7)`. FAIL: the request failed (error type only).
* `config/config.example.yaml`: commented examples.

Not in CR-8: several servers or keys per agent; a model for the orchestrator other than
`llm.model_id`; the model in the audit rows (the start line, `session_info` and the doctor show it).

## Tests

`tests/test_agent_models.py`, 15 cases: own > group > `llm.model_id`; empty or non-text values
refused; the resolver gives the group and its sub-agent their models (no resolver: one model);
the runtime builds each model once and keeps the orchestrator on `llm.model_id`; nothing changes
without agent models; an unknown name stops Champion (also with a given model); start line and
`session_info`; no start line without agent models; doctor line and models checked; tool-call check
(Chat Completions OK and WARN, Responses `mcp_call` WARN and `function_call` OK); `--online` runs it.

Mutation checks: resolver ignored: 2 fail; no group model: 1 fails; no name check: 1 fails.
Serverless: `main` 504 passed (489 + 15); `track/pydyna` with CR-7 merged and CR-8: 689 passed,
13 skipped. On the track, `agents.pydyna_code.model_id: atlas/glm-5.3-flash` gave
`agent_models == {"pydyna_code_agent": "atlas/glm-5.3-flash"}`; the orchestrator stayed on
`atlas/gpt-oss-120b` (Chat Completions); two model objects built.

## Linux check (user)

After `main` is merged into `track/pydyna` and pulled, in `Champion-pydyna/config/config.yaml`:

```yaml
llm:
  model_id: atlas/gpt-oss-120b
  api: chat
  model_ids: [atlas/qwen3.8-27b, atlas/glm-5.3-flash]   # optional: the doctor checks them too
agents:
  pydyna_code:
    model_id: atlas/glm-5.3-flash
```

1. `champion doctor --online`: "Agent models" line; `Model ... succeeded` and `Model ... tools` OK for
   all three models. A WARN "answered without calling the tool" means that model is not fit for an
   agent.
2. `pytest -q`: all pass.
3. `chat --level 1.2`: start line `Agent models: pydyna_code_agent atlas/glm-5.3-flash; ...`, then the
   T1.2 live chat (steps a-e of `docs/steps/pydyna-10-code-agent.md`).
4. Optional: the same T1.2 prompt with `pydyna_code` on each model; compare whether
   `check_pydyna_script` passes the first time.

## Status

Built 28 Nov 2026 on `main` on top of CR-7 (`e84ccc1`); committed 28 Nov 2026 (user OK). Linux check
pending (after the merge into `track/pydyna`).
