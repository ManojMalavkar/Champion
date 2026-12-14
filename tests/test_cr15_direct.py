"""CR-15: a request Champion answers itself with a specialist's own tool, no model call.

Linux run 29 Nov 2026 (a3d1bc6): Keyword (atlas/gpt-oss-120b) chose lookup_keyword and wrote CSV although
its rule said keyword_fields; the server ignores tool_choice for that model (CR-14 diagnosis).
"""

import asyncio
import re

import pytest
from agents import RunContextWrapper, function_tool
from fake_model import FakeModel, text

from champion.agents import orchestrator as orch
from champion.chat import answer
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.specialists.base import DirectAnswer, SpecialistSpec
from champion.specialists.registry import check_spec
from champion.storage.audit import AuditLog
from champion.tools.guard import run_guarded

TABLE = "Keyword: *MAT_024\nAliases: *MAT_PIECEWISE_LINEAR_PLASTICITY\n\n| Field | Unit |\n| RO    | MPa  |\n"
HEADER = ("Demo/Fields answered directly with cr15_fields (Champion ran the tool on your message; "
          "no model was used):")
CALLS = []


async def _fields(ctx, name: str) -> str:
    CALLS.append(name)
    if name == "*CRASH":
        raise RuntimeError("boom")  # the SDK turns this into "An error occurred while running the tool ..."
    return await run_guarded(ctx, "cr15_fields", {"name": name}, lambda: "ERROR: bad" if name == "*BAD" else TABLE)


@function_tool
async def cr15_fields(ctx: RunContextWrapper, name: str) -> str:
    """Fields of one keyword (test)."""
    return await _fields(ctx, name)


@function_tool(is_enabled=False)
async def cr15_off(ctx: RunContextWrapper, name: str) -> str:
    """Never offered (test)."""
    return TABLE


def fields_request(message: str):
    names = set(re.findall(r"\*[A-Z][A-Z0-9_]+", message))
    return {"name": names.pop()} if len(names) == 1 and re.search(r"(?i)\bfields\b", message) else None


def group(*directs, tools=(cr15_fields, cr15_off)):
    member = SpecialistSpec(name="cr15_member", title="Fields", description="F.", instructions="F.",
                            tools=tools, direct_answers=tuple(directs))
    return SpecialistSpec(name="cr15_group", title="Demo", description="D.", instructions="D.", members=(member,))


@pytest.fixture
def make(tmp_path):
    from champion.policy.tool_policy import ToolRule, register
    register(ToolRule("cr15_fields", "none", "test"))
    (tmp_path / "work").mkdir()

    def build(spec, outputs=(), extra=""):
        (tmp_path / "c.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n{extra}")
        config = load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path)
        top = FakeModel(list(outputs))
        rt = ChampionRuntime(config, model=top, audit=AuditLog(),
                             agent_factory=lambda model: orch.build_orchestrator(model, [spec], config))
        return rt, top
    return build


FIELDS = DirectAnswer(tool="cr15_fields", match=fields_request)
ASK = "Show the fields of *MAT_024 with their units and source."


def test_a_matching_request_is_answered_by_the_tool_with_no_model_call(make):
    rt, top = make(group(FIELDS))  # no scripted output: a model call would fail
    events = []
    turn = asyncio.run(rt.ask(ASK, on_tool_event=events.append))
    assert turn.text == f"{HEADER}\n{TABLE}" and turn.verbatim and turn.usage.requests == 0 and top.calls == []
    assert [(e.phase, e.agent, e.tool, e.arguments) for e in events] == [
        ("start", "Demo/Fields", "cr15_fields", '{"name": "*MAT_024"}'),
        ("end", "Demo/Fields", "cr15_fields", '{"name": "*MAT_024"}')]
    rows = rt.audit.recent(5)
    assert [(r["tool"], r["agent"], r["decision"]) for r in rows] == [("cr15_fields", "Demo/Fields", "allow")]


def test_the_direct_turn_is_in_the_conversation_for_the_next_turn(make):
    rt, top = make(group(FIELDS), [text("RO is the density.")])
    asyncio.run(rt.ask(ASK))
    turn = asyncio.run(rt.ask("what is RO?"))
    assert turn.text.startswith("RO is the density.")
    seen = str(top.calls[0]["input"])
    assert ASK in seen and "answered directly with cr15_fields" in seen and "| RO    | MPa  |" in seen


def test_the_chat_prints_it_as_plain_text_with_the_tool_lines(make):
    rt, _ = make(group(FIELDS))
    lines, shown = [], []
    assert asyncio.run(answer(rt, ASK, lines.append, show_answer=shown.append))
    assert shown == [] and lines[0] == '          [Demo/Fields] -> cr15_fields({"name": "*MAT_024"})'
    assert lines[1].startswith("          [Demo/Fields] <- cr15_fields: ")
    assert lines[2] == "champion>" and lines[3] == f"{HEADER}\n{TABLE}"
    assert lines[4].startswith("  [0 tokens, 0 model call(s)] Answer record: #")  # CR-24.11


@pytest.mark.parametrize("message", ["hello", "Show the fields of *MAT_024 and *SECTION_SHELL.", "Explain *MAT_024."])
def test_no_match_goes_to_the_models(make, message):
    rt, top = make(group(FIELDS), [text("model answer")])
    turn = asyncio.run(rt.ask(message))
    assert turn.text.startswith("model answer") and len(top.calls) == 1


@pytest.mark.parametrize("name", ["*BAD", "*CRASH"])
def test_an_error_result_goes_to_the_models(make, name):
    rt, top = make(group(FIELDS), [text("model answer")])
    turn = asyncio.run(rt.ask(f"Show the fields of {name}."))
    assert turn.text.startswith("model answer") and len(top.calls) == 1 and not turn.verbatim


def test_several_matches_the_switch_and_a_tool_not_offered_go_to_the_models(make):
    other = DirectAnswer(tool="cr15_fields", match=lambda message: {"name": "*X"})
    for spec, extra in ((group(FIELDS, other), ""), (group(FIELDS), "orchestration:\n  direct_answers: false\n"),
                        (group(DirectAnswer(tool="cr15_off", match=fields_request)), "")):
        rt, top = make(spec, [text("model answer")], extra)
        assert asyncio.run(rt.ask(ASK)).text.startswith("model answer") and len(top.calls) == 1


def test_a_broken_matcher_never_answers(make):
    def broken(message):
        raise ValueError("boom")
    rt, top = make(group(DirectAnswer(tool="cr15_fields", match=broken)), [text("model answer")])
    assert asyncio.run(rt.ask(ASK)).text.startswith("model answer")


def test_check_spec_refuses_bad_direct_answers():
    bad_tool = group(DirectAnswer(tool="lookup_nothing", match=fields_request)).members[0]
    assert "direct_answers: lookup_nothing is not one of the agent's tools" in check_spec(bad_tool)
    not_callable = group(DirectAnswer(tool="cr15_fields", match="x")).members[0]
    assert "direct_answers: match of cr15_fields is not callable" in check_spec(not_callable)
    listed = SpecialistSpec(name="cr15_list", title="L", description="L.", instructions="L.",
                            tools=(cr15_fields,), direct_answers=[FIELDS])
    assert "direct_answers must be a tuple of DirectAnswer" in check_spec(listed)


FINAL = DirectAnswer(tool="cr15_fields", match=fields_request, final=True)


@pytest.mark.parametrize("name", ["*BAD", "*CRASH"])
def test_a_final_direct_answer_shows_its_error_and_no_model_is_called(make, name):
    rt, top = make(group(FINAL))  # no scripted output: a model call would fail
    turn = asyncio.run(rt.ask(f"Show the fields of {name}."))
    assert turn.text.startswith(HEADER + "\n") and turn.usage.requests == 0 and top.calls == []
    assert ("ERROR: bad" if name == "*BAD" else "An error occurred while running the tool") in turn.text


def test_final_is_off_by_default():
    assert DirectAnswer(tool="t", match=fields_request).final is False
