# CR-16: direct route (Champion calls the matched specialist with the user's words)

Date: 29 Nov 2026 (overnight, user: "build all tasks possible, commit and push each step"). Branch `main`.

## Why

Linux runs 28-29 Nov 2026: whenever the orchestrator wrote the task for a specialist it changed it
("MAT_ADD_EROSION", "MAT_PLASTIC_KINEMATIC", "PIECEWISE LINEAR PLASTICITY WITH KINEMATIC HARDENING",
"two nodes and one quad element"); CR-12 adds the user's words below the task, but the model still
summarises first and then rewrites the specialist's answer. CR-14 forces the first call with
`tool_choice`, which `atlas/gpt-oss-120b` ignores on our server.

## What

* `orchestration.route_mode: direct` (new default; `tool_choice` = CR-14 as before).
* `ChampionRuntime.direct_route()`: after CR-15 direct answers and before any model call; when the
  message matches exactly one offered specialist's `route_patterns`, Champion calls that specialist
  tool itself with `{"input": <the user's message>}` (audited as Champion; the specialist's own tools,
  approvals and sub-agents as usual). The orchestrator model is not called.
* Reply: the CR-13 verbatim reply when a group's one sub-agent answered (plain text, e.g.
  "PyDyna/Keyword answered (shown exactly as the specialist wrote it):"); otherwise
  "<Specialist> answered (Champion passed your message on word for word and did not rewrite the
  answer):", a blank line and the specialist's answer (Markdown). A "no", an ERROR or BLOCKED result is
  shown as it is. The usage line counts the specialist's model calls. The turn is kept in the session.
* No match, several matches (`required`), `route_first_call: false`: the orchestrator model decides.
* `orchestration.route_mode` is checked (direct or tool_choice).

## Tests

`tests/test_cr16_direct_route.py` (10): user's words once, header, no orchestrator call, call line,
audit as Champion, usage counted; group with one answer -> CR-13 verbatim; chat lines; session; no match
and switch off; several matches; tool_choice mode keeps CR-14; failed specialist shown as is; invalid
mode refused. CR-14 tests now run with `route_mode: tool_choice`. Mutations 12: 11 caught; "several ->
route" is equivalent (the name `required` is no tool, so the tool check returns too).
Serverless `main` 589 passed.

## Not covered

A message that matches no route still goes through the orchestrator model (and its rewriting).
