"""CR-13.1: a verbatim reply is printed as plain text; a stop_at_tools result is the agent's answer.

Linux run 29 Nov 2026 (903bb26, qwen orchestrator): the Keyword answer reached the user unchanged, but
as CSV, and the terminal's Markdown renderer joined its lines (and the header) into one paragraph.
"""

import asyncio

import pytest
from agents import function_tool
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.chat import answer
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.specialists.base import SpecialistSpec
from champion.specialists.registry import check_spec
from champion.storage.audit import AuditLog

TABLE = ("Keyword: *MAT_024\nAliases: *MAT_PIECEWISE_LINEAR_PLASTICITY\nSources (whole record): a; b\n\n"
         "| Field | Unit            |\n| ----- | --------------- |\n| MID   | not in the data |\n| RO    | tonne/mm^3      |\n")
HEADER = "Demo/Fields answered (shown exactly as returned; Champion did not rewrite it):"
CALLS = []


@function_tool
def fmt_fields(name: str) -> str:
    """The fields table of one keyword (test)."""
    CALLS.append(name)
    return "ERROR: unknown" if name == "bad" else TABLE


MEMBER = SpecialistSpec(name="cr131_fields", title="Fields", description="Fields.", instructions="Fields.",
                        tools=(fmt_fields,), stop_at_tools=("fmt_fields",))
GROUP = SpecialistSpec(name="cr131_group", title="Demo", description="Demo.", instructions="Lead.", members=(MEMBER,))


@pytest.fixture
def config(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n")
    return load_config(tmp_path / "cfg" / "config.yaml", env={}, cwd=tmp_path)


def runtime(config, member_outputs, top_outputs=None):
    top = FakeModel(top_outputs or [tool_call("cr131_group_agent", {"input": "fields of *MAT_024"}), text("REWRITE")])
    group = FakeModel([tool_call("cr131_fields_agent", {"input": "*MAT_024"}), text("group rewrite")])
    member = FakeModel(member_outputs)
    models = {"cr131_group": group, "cr131_fields": member}
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, [GROUP], config, models=lambda spec, parent: models[spec.name]))
    return rt, member


def test_a_stop_at_tools_result_is_the_answer_byte_for_byte(config):
    rt, member = runtime(config, [tool_call("fmt_fields", {"name": "*MAT_024"})])  # no second output: not called again
    turn = asyncio.run(rt.ask("Show the fields of *MAT_024."))
    assert turn.verbatim and turn.text == f"{HEADER}\n{TABLE}"
    assert len(member.calls) == 1  # the model never saw the table to rewrite it


def test_an_error_result_goes_back_to_the_model(config):
    rt, member = runtime(config, [tool_call("fmt_fields", {"name": "bad"}), text("not found, sorry")])
    turn = asyncio.run(rt.ask("Show the fields of *BAD."))
    assert len(member.calls) == 2 and turn.text.endswith("not found, sorry")


def test_a_verbatim_reply_is_printed_as_plain_text_with_every_line(config):
    rt, _ = runtime(config, [tool_call("fmt_fields", {"name": "*MAT_024"})])
    lines, shown = [], []
    ok = asyncio.run(answer(rt, "Show the fields of *MAT_024.", lines.append, show_answer=shown.append))
    assert ok and shown == []  # not the Markdown printer
    i = lines.index("champion>")
    assert lines[i + 1] == f"{HEADER}\n{TABLE}"  # header on its own line, then the table unchanged
    assert lines[i + 1].splitlines()[1:4] == TABLE.splitlines()[:3]


def test_champions_own_reply_still_uses_the_markdown_printer(config):
    rt, _ = runtime(config, [], top_outputs=[text("**hi**")])
    lines, shown = [], []
    asyncio.run(answer(rt, "hello", lines.append, show_answer=shown.append))
    assert shown and shown[0].startswith("**hi**") and "champion>" not in lines


def test_check_spec_refuses_bad_stop_at_tools():
    other = SpecialistSpec(name="cr131_other", title="O", description="O.", instructions="O.",
                           tools=(fmt_fields,), stop_at_tools=("lookup_nothing",))
    assert "stop_at_tools: lookup_nothing is not one of the agent's tools" in check_spec(other)
    listed = SpecialistSpec(name="cr131_list", title="O", description="O.", instructions="O.",
                            tools=(fmt_fields,), stop_at_tools=["fmt_fields"])
    assert "stop_at_tools must be a tuple of tool names" in check_spec(listed)
