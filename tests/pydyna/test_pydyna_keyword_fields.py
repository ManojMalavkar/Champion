"""T1.1.2: the fields of one keyword in a fixed form built in code; Keyword's answer is that text.

Linux run 29 Nov 2026 (903bb26, qwen orchestrator): routing and the CR-13 relay worked, but the Keyword
model chose CSV and left out "Aliases: *MAT_PIECEWISE_LINEAR_PLASTICITY".
"""

import asyncio
import shutil
from pathlib import Path

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.chat import answer
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.policy.tool_policy import rule_for
from champion.specialists.pydyna import PYDYNA
from champion.specialists.pydyna import tools as pt
from champion.specialists.registry import check_spec
from champion.storage.audit import AuditLog
from champion.tools.guard import ToolError

FIXTURES = Path(__file__).parent / "fixtures" / "knowledge-base"
KEYWORD = PYDYNA.members[0]
HEADER = "PyDyna/Keyword answered (shown exactly as returned; Champion did not rewrite it):"


@pytest.fixture
def config(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "knowledge" / "pydyna" / "knowledge-base")
    (tmp_path / "config").mkdir()
    (tmp_path / "work").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n")
    return load_config(tmp_path / "config" / "config.yaml", env={}, cwd=tmp_path)


def test_the_fields_table_has_keyword_aliases_sources_and_one_row_per_field(config):
    out = pt.fields_table(config, "mat_024")
    lines = out.splitlines()
    assert lines[:2] == ["Keyword: *MAT_024", "Aliases: *MAT_PIECEWISE_LINEAR_PLASTICITY"]
    assert "Sources (whole record): PyDyna codegen schema, curated reference" in lines
    header = next(line for line in lines if line.startswith("| Field"))
    assert [c.strip() for c in header.strip("|").split("|")] == list(pt.FIELD_COLUMNS)
    rows = {r.split("|")[1].strip(): [c.strip() for c in r.strip("|").split("|")] for r in lines
            if r.startswith("| ") and not r.startswith(("| Field", "| -"))}
    assert list(rows)[:3] == ["MID", "RO", "E"]  # the record's order
    assert rows["RO"][4] == "tonne/mm^3" and rows["SIGY"][4] == "MPa"  # curated units
    assert rows["MID"][4] == pt.NO_UNIT and rows["LCSS"][4] == pt.NO_UNIT  # never a unit from memory
    assert rows["PR"][5] == "0.0 .. 0.5" and rows["PR"][6] == "yes" and rows["LCSS"][3] == "0"
    assert len({len(r) for r in lines if r.startswith("|")}) == 1  # aligned: every table line equally long
    assert out.endswith(pt.FIELDS_NOTE + "\n")


def test_an_alias_says_what_was_asked_and_an_unknown_keyword_is_an_error(config):
    out = pt.fields_table(config, "*MAT_PIECEWISE_LINEAR_PLASTICITY")
    assert out.startswith("Keyword: *MAT_024\n") and "Asked as: *MAT_PIECEWISE_LINEAR_PLASTICITY" in out
    with pytest.raises(ToolError, match="not in the PyDyna knowledge base"):
        pt.fields_table(config, "*NOTHING_LIKE_IT")


def test_keyword_stops_at_keyword_fields_and_the_tool_has_a_policy_entry():
    assert KEYWORD.stop_at_tools == ("keyword_fields",) and "keyword_fields" in KEYWORD.tool_names
    assert rule_for("keyword_fields").right == "none" and rule_for("keyword_fields").approval == "never"
    assert check_spec(PYDYNA) == []
    assert "call keyword_fields once" in " ".join(KEYWORD.instructions.split())


def test_the_user_sees_the_table_from_the_code_unchanged_and_as_plain_text(config):
    question = "Show the fields of *MAT_024 with their units and source."
    top = FakeModel([tool_call("pydyna_agent", {"input": question}), text("REWRITE")])
    group = FakeModel([tool_call("pydyna_keyword_agent", {"input": "*MAT_024"}), text("group rewrite")])
    keyword = FakeModel([tool_call("keyword_fields", {"keyword_name": "*MAT_024"})])  # never called again
    models = {"pydyna": group, "pydyna_keyword": keyword}
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, [PYDYNA], config, models=lambda spec, parent: models.get(spec.name) or FakeModel([text("x")])))
    lines, shown = [], []
    assert asyncio.run(answer(rt, question, lines.append, show_answer=shown.append))
    expected = f"{HEADER}\n{pt.fields_table(config, '*MAT_024')}"
    assert shown == [] and lines[lines.index("champion>") + 1] == expected
    assert len(keyword.calls) == 1 and "REWRITE" not in "\n".join(lines)
