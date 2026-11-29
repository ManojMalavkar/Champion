"""CR-12: the user's words reach the specialists; a single sub-agent answer is passed on unchanged.

Linux runs 28-29 Nov 2026: the orchestrator and the PyDyna leader added plate sizes and "(e.g., LS-DYNA
manual)" to the task; PyDyna sent its Keyword sub-agent only "*MAT_024" and rewrote the correct Keyword
table with "LS-Dyna Manual" and units from memory.
"""

import asyncio
import json

import pytest
from agents import RunConfig, Runner
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.context import ChampionContext
from champion.specialists.base import SpecialistSpec
from champion.storage.audit import AuditLog

USER = "Show the fields of *MAT_024 with their units and source."
TABLE = "*MAT_024 aliases *MAT_PIECEWISE_LINEAR_PLASTICITY; sources: PyDyna codegen schema | ETAN unit: not in the data"

MEMBER = SpecialistSpec(name="cr12_member", title="Keyword", description="Keywords.", instructions="Look up.")
GROUP = SpecialistSpec(name="cr12_group", title="PyDyna", description="PyDyna.", instructions="Lead.",
                       members=(MEMBER,))
SOLO = SpecialistSpec(name="cr12_solo", title="Solo", description="Solo.", instructions="Answer.")


@pytest.fixture
def context(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n")
    config = load_config(tmp_path / "cfg" / "config.yaml", env={}, cwd=tmp_path)
    context = ChampionContext.from_config(config, level="1.1", audit=AuditLog())
    context.user_request = USER
    return context


def run(context, top, spec, models):
    agent = orch.build_orchestrator(top, [spec], context.config, models=lambda s, parent: models[s.name])
    asyncio.run(Runner.run(agent, USER, context=context, run_config=RunConfig(tracing_disabled=True)))
    return json.dumps(top.calls[1]["input"], default=str)  # what the orchestrator got back


def sent(model, call=0):
    """The task text the agent's model received."""
    value = model.calls[call]["input"]
    if isinstance(value, str):
        return value
    return "\n".join(item["content"] for item in value if isinstance(item, dict) and isinstance(item.get("content"), str))


def test_the_specialist_gets_the_users_words_below_the_summary(context):
    top = FakeModel([tool_call("cr12_solo_agent", {"input": "List *MAT_024 fields and the source (e.g., LS-DYNA manual)"}),
                     text("reply")])
    solo = FakeModel([text("answer")])
    run(context, top, SOLO, {"cr12_solo": solo})
    got = sent(solo)
    assert "List *MAT_024 fields and the source (e.g., LS-DYNA manual)" in got
    assert "The user's request, word for word" in got and "follow these words and add nothing" in got
    assert f'"""\n{USER}\n"""' in got


def test_the_sub_agent_gets_the_groups_task_and_its_only_answer_is_passed_on_unchanged(context):
    top = FakeModel([tool_call("cr12_group_agent", {"input": "fields and source (e.g., LS-DYNA manual)"}),
                     text("reply")])
    group = FakeModel([tool_call("cr12_member_agent", {"input": "*MAT_024"}),
                       text("Source: LS-Dyna Manual; ETAN unit MPa")])  # the group's rewrite
    member = FakeModel([text(TABLE)])
    seen = run(context, top, GROUP, {"cr12_group": group, "cr12_member": member})
    task = sent(member)
    assert "*MAT_024" in task and "The task PyDyna received from Champion, word for word" in task
    assert "fields and source (e.g., LS-DYNA manual)" in task and USER in task  # the group's task, with the user's words
    assert TABLE in seen and "[PyDyna/Keyword's answer, passed on unchanged by PyDyna]" in seen
    assert "LS-Dyna Manual" not in seen and "ETAN unit MPa" not in seen
    assert context.relay == {}  # nothing left after the group's run


def test_a_group_that_asked_twice_keeps_its_own_answer(context):
    top = FakeModel([tool_call("cr12_group_agent", {"input": "fields"}), text("reply")])
    group = FakeModel([tool_call("cr12_member_agent", {"input": "a"}, "c1") + tool_call("cr12_member_agent", {"input": "b"}, "c2"),
                       text("combined answer")])
    member = FakeModel([text("one"), text("two")])
    seen = run(context, top, GROUP, {"cr12_group": group, "cr12_member": member})
    assert "combined answer" in seen and "passed on unchanged" not in seen


def test_nothing_is_added_without_a_user_request_or_when_it_is_the_same():
    raw = json.dumps({"input": USER})
    assert orch.with_original_task(raw, USER, "The user's request") == raw
    assert orch.with_original_task(json.dumps({"input": "x"}), "  ", "The user's request") == json.dumps({"input": "x"})
    assert orch.with_original_task("not json", USER, "x") == "not json"
    long = orch.with_original_task(json.dumps({"input": "x"}), "y" * 9000, "L")
    assert "y" * orch.VERBATIM_CHARS + "\n" in json.loads(long)["input"]
    assert "y" * (orch.VERBATIM_CHARS + 1) not in json.loads(long)["input"]


def test_a_failed_or_declined_group_keeps_its_result():
    entry = {"task": "t", "answers": [("PyDyna/Keyword", TABLE)]}
    failed = "ERROR: specialist PyDyna failed (ModelBehaviorError). Do not retry"
    assert orch.single_answer(GROUP, entry, failed) == (failed, None)
    assert orch.single_answer(GROUP, entry, orch.DECLINED_ANSWER) == (orch.DECLINED_ANSWER, None)
    assert orch.single_answer(GROUP, None, "own") == ("own", None)


def test_ask_records_the_users_words_without_pending_notes(context, monkeypatch):
    from champion.core import runtime as runtime_module
    rt = runtime_module.ChampionRuntime(context.config, model=FakeModel([text("hi")]), audit=AuditLog())
    monkeypatch.setattr(rt, "pending_notes", lambda: "[note]\n\n")
    asyncio.run(rt.ask("hello there"))
    assert rt.context.user_request == "hello there" and rt.context.relay == {}


def test_the_rules_say_so():
    text_ = " ".join(orch.orchestrator_instructions([SOLO]).split())
    assert "Champion adds the user's message word for word below your task" in text_
    assert 'A result marked "passed on unchanged" is a sub-agent\'s own answer' in text_
    group = " ".join(orch.GROUP_RULES.split())
    assert "Champion adds the task you received below it, word for word" in group
    assert "Champion passes its answer on unchanged" in group
