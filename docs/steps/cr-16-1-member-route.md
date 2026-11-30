# CR-16.1: member route inside a group (the sub-agent gets the user's words)

Date: 30 Nov 2026 (user: "Build CR-16.1, T1.2.6, T1.3.2, T1.1.4"). Branch `main`.

## Why

Linux 30 Nov 2026 (`5dede1f` / `4de8e28`): CR-16 sent "Explain *MAT_024." word for word to PyDyna,
but PyDyna's model wrote its own task for each sub-agent: "MAT_024" for Keyword; "use Model, Part,
Material, Node, Element" for Code; "conversion to a pandas DataFrame ... global_energies.csv" for
DPF-Core. The sub-agents followed that summary (CR-12 adds the user's words only below it).

## What

* `build_specialist_tool` of a group: `member_route()` before the group's own model. When the group's
  task is the user's message word for word (CR-16 direct route, or the orchestrator passed it
  unchanged) and exactly one member's `route_patterns` match it (members offered at this level only),
  Champion calls that member with `{"input": <the user's message>}`. The group's model is not called.
* Lines: `[Group] -> member_agent({"input": ...})` and its `<-` line (recorder `direct_call` /
  `direct_result`); audit as the group (e.g. PyDyna); the member's model calls count in the usage line.
* The member's answer is the group's single answer, so the reply is the CR-13 verbatim reply
  (e.g. "PyDyna/Code answered (shown exactly as returned; ...)").
* No match, several matches, a task that differs from the user's message, or
  `orchestration.member_routes: false`: the group's model decides as before.

* `check_spec`: a member of a group may now declare `route_patterns` (CR-14 refused them; they had no
  use below the top level before CR-16.1).

## Tests

`tests/test_cr161_member_route.py` (7); `tests/test_cr14_routing.py` updated (a member may declare them).
Mutations 9, all caught (never, several -> first, any task, switch ignored, rewritten task sent, no
lines, usage lost, audit agent, CR-14 member refusal kept). Serverless `main` 596 passed.
