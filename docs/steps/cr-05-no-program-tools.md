# CR-5: agents that take no program tools

Branch `main`, built 29 Nov 2026 on `e46f370` (approved by the user 28 Nov 2026; mandatory before
T1.4). Committed and pushed 29 Nov 2026 (user OK), merged into `track/pydyna`; Linux check pending.

## Why

T1.2 (track `track/pydyna`): `attach_program_tools` (M2) adds a trusted program to whichever agent
its manifest entry names. A trusted entry with `agent: pydyna_code` was attached to the PyDyna Code
sub-agent as `program_echo_args` without a problem line, although that agent must run nothing. The
track could only mark it with a placeholder (`extra={"programs": False}`) that M2 ignored.

## Change

* `SpecialistSpec.accepts_program_tools: bool = True` (`champion/specialists/base.py`). `False`:
  M2 never attaches `program_<name>`, `programs_list` or `program_run` to this agent.
* Fail closed: `programs.tools.accepts_programs(agent)` is true only for exactly `True`; any other
  value (`"yes"`, `1`, `None`) refuses, and `check_spec` reports "accepts_program_tools must be True
  or False" (the spec is then not offered at all).
* `attach_program_tools` checks the flag before adding a program (problem line "program X not
  offered: agent Y takes no program tools (accepts_program_tools=False)", shown at chat start with the
  other specialist problems), and again when it rebuilds the specs.
* Cannot be overridden: a program manifest entry has no such key (an `accepts_program_tools` key makes
  the entry invalid: unknown key); a track program (`register_program`) is refused the same way; the
  flag is on the frozen spec, not in config.
* Reported: `champion programs list|check` print "not offered: X: agent Y takes no program tools ..."
  and `check` exits 1; `champion doctor` shows the program as WARN with the same reason.
* Track: `pydyna_code` sets `accepts_program_tools=False` (replaces the placeholder).

A group and its members are separate agents: `pydyna_code` refusing does not stop a program declared
for the group `pydyna` (the group leader itself gets it). No such program is declared today.

## Tests

`tests/test_cr05_program_tools.py` (10): default accepts, `False` refuses with the reason and leaves
the spec untouched; a refusing member inside a group (group and other member still get theirs, the
rebuilt group keeps the flag); more programs than `programs.max_direct_tools` give no
`programs_list`/`program_run` (Linux gets them as a control); `"yes"`, `1`, `None`, `"True"` refuse
and fail `check_spec`; a manifest key cannot override; a trusted track program is refused; CLI
`list`/`check` and doctor report it (and `check` returns 0 again once the agent is gone). Track:
`tests/pydyna/test_pydyna_guard.py` checks `CODE.accepts_program_tools is False` and no placeholder.

Mutations (each fails tests): attach ignores the flag 8 failed; truthy instead of `is True` 3;
CLI ignores refusals 1; doctor ignores refusals 1; no type check in `check_spec` 4;
`refused_programs` finds nothing 1. Serverless: `main` 554 passed (openai-agents 0.24.0).

## Limitations

* The flag covers M2 program tools only. Other tools an agent gets are still decided by its own
  `tools` (the Code sub-agent has no `shell_run` or `run_check`; that is checked by the track test).
* M3 (code execution) does not exist yet; T1.4 will need its own rule for which agents may run code.

## Linux check

`git pull`, `pytest -q`. Then, with a trusted program in `~/.champion/programs/programs.yaml` whose
`agent` is `pydyna_code`: `champion programs check` shows "not offered: ... takes no program tools"
and exits 1; `champion doctor` shows it as WARN; the chat start line lists it under the problems and
not under "Programs:".
