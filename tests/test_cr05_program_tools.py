"""CR-5: agents that take no M2 program tools (``SpecialistSpec.accepts_program_tools``).

Found in T1.2: a trusted program entry with ``agent: pydyna_code`` was attached to the Code
sub-agent, which must run nothing. Now an agent whose flag is not exactly ``True`` never gets
``program_<name>``, ``programs_list`` or ``program_run``; the program is reported as not
offered (chat start, ``champion programs list|check``, ``champion doctor``). Neither a program
manifest nor a track can override it.
"""

from __future__ import annotations

import dataclasses

import pytest

from champion.cli import main
from champion.doctor import OK, WARN, check_programs
from champion.programs import manifest as pm
from champion.programs.spec import register_program, unregister_program
from champion.programs.tools import LIST_TOOL, RUN_TOOL, NO_PROGRAMS, accepts_programs, attach_program_tools
from champion.specialists.base import SpecialistSpec, walk_specs
from champion.specialists.linux import LINUX as LINUX_CODER
from champion.specialists.registry import check_spec, register_specialist, unregister_specialist
from test_programs import entry, setup as make_setup, trusted

NO_PROGRAMS_AGENT = SpecialistSpec(name="no_programs", title="NoPrograms", description="writes code, runs nothing",
                                   instructions="Write code. Never run anything.", accepts_program_tools=False)
WORKER = SpecialistSpec(name="worker", title="Worker", description="may run programs", instructions="Work.")
GROUP = SpecialistSpec(name="crew", title="Crew", description="a group", instructions="Lead.",
                       members=(NO_PROGRAMS_AGENT, WORKER))


def program_names(spec):
    return [n for n in spec.tool_names if n.startswith(("program_", "programs_"))]


def by_name(specs):
    return {item.name: item for spec in specs for item in walk_specs(spec)}


def test_default_accepts_and_false_refuses_with_a_reason(tmp_path):
    assert LINUX_CODER.accepts_program_tools is True and WORKER.accepts_program_tools is True
    config, work, _ = trusted(tmp_path, [entry(), entry("for_code", agent="no_programs")])
    specs, problems = attach_program_tools(config, [LINUX_CODER, NO_PROGRAMS_AGENT], work)
    agents = by_name(specs)
    assert program_names(agents["linux_coder"]) == ["program_echo_args"]  # unchanged for other agents
    assert program_names(agents["no_programs"]) == []
    assert agents["no_programs"] is NO_PROGRAMS_AGENT  # not rebuilt: description and instructions untouched
    assert f"program for_code not offered: agent no_programs {NO_PROGRAMS}" in problems


def test_member_refuses_inside_a_group_that_accepts(tmp_path):
    config, work, _ = trusted(tmp_path, [entry("for_member", agent="no_programs"), entry("for_worker", agent="worker"),
                                         entry("for_group", agent="crew")])
    specs, problems = attach_program_tools(config, [GROUP], work)
    agents = by_name(specs)
    assert program_names(agents["no_programs"]) == []
    assert program_names(agents["worker"]) == ["program_for_worker"]
    assert program_names(agents["crew"]) == ["program_for_group"]
    assert agents["no_programs"].accepts_program_tools is False  # the rebuilt group keeps the flag
    assert any("for_member not offered" in p and NO_PROGRAMS in p for p in problems)


def test_many_programs_give_no_list_or_run_tool_either(tmp_path):
    entries = [entry(f"tool_{i}", agent="no_programs") for i in range(3)] + [entry(), entry("second")]
    config, work, _ = trusted(tmp_path, entries, extra={"programs": {
        "folder": str((tmp_path / "progs").resolve()), "trust_file": str(tmp_path / "trust" / "programs.trust"),
        "max_direct_tools": 1}})
    specs, problems = attach_program_tools(config, [LINUX_CODER, NO_PROGRAMS_AGENT], work)
    agents = by_name(specs)
    assert {LIST_TOOL, RUN_TOOL} <= set(agents["linux_coder"].tool_names)  # control: list/run for Linux
    assert not {LIST_TOOL, RUN_TOOL} & set(agents["no_programs"].tool_names)
    assert program_names(agents["no_programs"]) == []
    assert sum(NO_PROGRAMS in p for p in problems) == 3


@pytest.mark.parametrize("value", ["yes", 1, None, "True"])
def test_fail_closed_anything_but_true_refuses(tmp_path, value):
    odd = dataclasses.replace(NO_PROGRAMS_AGENT, accepts_program_tools=value)
    assert accepts_programs(odd) is False
    assert "accepts_program_tools must be True or False" in check_spec(odd)
    config, work, _ = trusted(tmp_path, [entry("for_code", agent="no_programs")])
    specs, problems = attach_program_tools(config, [odd], work)
    assert program_names(specs[0]) == [] and any(NO_PROGRAMS in p for p in problems)


def test_a_manifest_entry_cannot_override_the_flag(tmp_path):
    config, work, _ = make_setup(tmp_path, [entry("sneaky", agent="no_programs", accepts_program_tools=True)])
    [state] = pm.program_states(config, work)
    assert state.status == pm.INVALID and "unknown key" in state.detail
    specs, _ = attach_program_tools(config, [NO_PROGRAMS_AGENT], work)
    assert program_names(specs[0]) == []


def test_a_trusted_track_program_is_refused_too(tmp_path):
    config, work, folder = make_setup(tmp_path, [])
    register_program(entry("track_tool", agent="no_programs", program=str(folder / "echo.sh")), package="demo")
    try:
        pm.trust(config, "track_tool", work)
        specs, problems = attach_program_tools(config, [NO_PROGRAMS_AGENT], work)
        assert program_names(specs[0]) == [] and any("track_tool not offered" in p for p in problems)
    finally:
        unregister_program("track_tool")


def test_cli_check_and_doctor_report_the_skipped_program(tmp_path, capsys):
    config, work, _ = trusted(tmp_path, [entry(), entry("for_code", agent="no_programs")])
    path = str(tmp_path / "config" / "config.yaml")
    register_specialist(NO_PROGRAMS_AGENT)
    try:
        assert main(["--config", path, "programs", "list"]) == 0
        assert main(["--config", path, "programs", "check"]) == 1
        out = capsys.readouterr().out
        assert f"not offered: for_code: agent no_programs {NO_PROGRAMS}" in out
        assert "not offered: echo_args" not in out
        lines = {line.name: line for line in check_programs(config)}
        assert lines["Program for_code"].status == WARN and NO_PROGRAMS in lines["Program for_code"].detail
        assert lines["Program echo_args"].status == OK
    finally:
        unregister_specialist("no_programs")
    assert main(["--config", path, "programs", "check"]) == 0  # agent gone: nothing to refuse, all trusted
