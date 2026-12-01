"""CR-16.1: inside a group, Champion calls the one matching sub-agent with the user's words.

Linux 30 Nov 2026 (5dede1f / 4de8e28): CR-16 sent the user's words to PyDyna, but PyDyna's model
rewrote them for its sub-agents: "MAT_024" for Keyword; "Model, Part, Material" classes for Code;
pandas and global_energies.csv for DPF-Core.
"""

import asyncio

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.chat import answer
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.specialists.base import SpecialistSpec
from champion.storage.audit import AuditLog

USER = "Write a script energies.py for binout0000."
CODE = SpecialistSpec(name="g161_code", title="Code", description="C.", instructions="C.",
                      route_patterns=(r"(?i)\bscript\b",))
DPF = SpecialistSpec(name="g161_dpf", title="DPF", description="D.", instructions="D.",
                     route_patterns=(r"(?i)\bbinout\w*\b",))
PLAIN = SpecialistSpec(name="g161_plain", title="Plain", description="P.", instructions="P.")
ONLY_CODE = SpecialistSpec(name="g161_only", title="Only", description="O.", instructions="O.",
                           route_patterns=(r"(?i)\bscript\b",))


def group(*members):
    return SpecialistSpec(name="g161", title="Group", description="G.", instructions="Route.", members=members,
                          route_patterns=(r"(?i)\bbinout\w*\b", r"(?i)\bscript\b"))


def make(tmp_path, spec, models, top=None, extra=""):
    (tmp_path / "work").mkdir(exist_ok=True)
    (tmp_path / "c.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n{extra}")
    config = load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path)
    top = top or FakeModel([])
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, [spec], config, models=lambda s, parent: models.get(s.name) or FakeModel([text("x")])))
    return rt, top


def test_the_one_matching_member_gets_the_users_words_and_the_group_model_is_not_called(tmp_path):
    group_model, member = FakeModel([]), FakeModel([text("only the script")])
    rt, top = make(tmp_path, group(ONLY_CODE, PLAIN), {"g161": group_model, "g161_only": member})
    events = []
    turn = asyncio.run(rt.ask(USER, on_tool_event=events.append))
    assert turn.text == f"{orch.VERBATIM_HEADER.format(agent='Group/Only')}\nonly the script" and turn.verbatim
    assert top.calls == [] and group_model.calls == [] and turn.usage.requests == 1
    sent = str(member.calls[0]["input"])
    assert sent.count(USER) == 1 and "summary" not in sent
    assert [(e.phase, e.agent, e.tool) for e in events] == [
        ("start", "Champion", "g161_agent"), ("start", "Group", "g161_only_agent"),
        ("end", "Group", "g161_only_agent"), ("end", "Champion", "g161_agent")]
    assert [(r["tool"], r["agent"]) for r in rt.audit.recent(5)] == [("g161_only_agent", "Group"),
                                                                     ("g161_agent", "Champion")]


def test_the_chat_shows_the_member_line_under_the_group(tmp_path):
    rt, _ = make(tmp_path, group(ONLY_CODE, PLAIN), {"g161": FakeModel([]), "g161_only": FakeModel([text("done")])})
    lines = []
    assert asyncio.run(answer(rt, USER, lines.append, show_answer=lambda t: None))
    assert lines[0].startswith("  -> g161_agent(") and lines[1].startswith("      [Group] -> g161_only_agent(")
    assert USER in lines[1]


def test_members_of_a_top_level_group_may_declare_route_patterns():
    from champion.specialists.registry import check_spec
    assert check_spec(group(ONLY_CODE, PLAIN)) == [] and check_spec(group(CODE, DPF)) == []


def test_several_matching_members_go_to_the_group_model(tmp_path):
    group_model = FakeModel([text("group answer")])
    rt, _ = make(tmp_path, group(CODE, DPF), {"g161": group_model})
    turn = asyncio.run(rt.ask(USER))
    assert len(group_model.calls) == 1 and "group answer" in turn.text


def test_no_matching_member_goes_to_the_group_model(tmp_path):
    group_model = FakeModel([text("group answer")])
    rt, _ = make(tmp_path, group(DPF, PLAIN), {"g161": group_model})
    asyncio.run(rt.ask("Write a script x.py"))
    assert len(group_model.calls) == 1


def test_a_task_the_orchestrator_wrote_goes_to_the_group_model(tmp_path):
    top = FakeModel([tool_call("g161_agent", {"input": "First step: only the imports."}), text("done")])
    group_model = FakeModel([text("group answer")])
    rt, _ = make(tmp_path, group(ONLY_CODE, PLAIN), {"g161": group_model}, top=top,
                 extra="orchestration:\n  route_first_call: false\n")
    asyncio.run(rt.ask(USER))
    assert len(group_model.calls) == 1


def test_the_switch_turns_it_off(tmp_path):
    group_model = FakeModel([text("group answer")])
    rt, _ = make(tmp_path, group(ONLY_CODE, PLAIN), {"g161": group_model},
                 extra="orchestration:\n  member_routes: false\n")
    asyncio.run(rt.ask(USER))
    assert len(group_model.calls) == 1
