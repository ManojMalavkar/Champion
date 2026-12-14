"""T1.1.2: the fields of one keyword in a fixed form built in code; Keyword's answer is that text.

Linux run 29 Nov 2026 (903bb26, qwen orchestrator): routing and the CR-13 relay worked, but the Keyword
model chose CSV and left out "Aliases: *MAT_PIECEWISE_LINEAR_PLASTICITY".
"""

import asyncio
import json
import re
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
    assert out.splitlines()[-1].startswith(pt.FIELDS_NOTE)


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
    rt.agent.champion_direct = ()  # T1.1.3: this test is the model path (CR-15 direct answer off)
    lines, shown = [], []
    assert asyncio.run(answer(rt, question, lines.append, show_answer=shown.append))
    expected = f"{HEADER}\n{pt.fields_table(config, '*MAT_024')}"
    assert shown == [] and lines[lines.index("champion>") + 1] == expected
    assert len(keyword.calls) == 1 and "REWRITE" not in "\n".join(lines)



def big_record(fields=36, meaning=300):
    """Like the real *MAT_024 (30+ fields with long schema descriptions), not like the small fixture."""
    params = {f"F{i:02d}": {"type": "float", "card": i // 8 + 1, "required": False, "default": 0.0,
                            "description": f"field {i} " + "long schema text " * (meaning // 17)}
              for i in range(fields)}
    return json.dumps({"keyword": "*MAT_024", "aliases": ["*MAT_PIECEWISE_LINEAR_PLASTICITY"],
                       "category": "material", "description": "d " * 200, "parameters": params,
                       "sources": ["PyDyna codegen schema", "curated reference"]})


def config_with_limit(tmp_path, limit):
    (tmp_path / "w2").mkdir(exist_ok=True)
    (tmp_path / "c2.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'w2'}'\n"
                                      f"  max_output_chars: {limit}\n")
    return load_config(tmp_path / "c2.yaml", env={}, cwd=tmp_path)


def test_t1121_a_big_record_fits_the_output_limit_and_is_never_cut(tmp_path, monkeypatch):
    """Linux 29 Nov 2026: keyword_fields returned exactly 12000 characters (cut); PyDyna asked again."""
    monkeypatch.setattr(pt, "lookup", lambda config, name: big_record())
    config = config_with_limit(tmp_path, 12000)
    out = pt.fields_table(config, "*MAT_024")
    assert len(out) <= 12000 and "[output cut" not in out
    rows = [r for r in out.splitlines() if re.match(r"\| F\d", r)]
    assert len(rows) == 36  # every field, none lost
    meanings = [r.strip("|").split("|")[-1].strip() for r in rows]
    assert all(len(m) <= pt.MEANING_CHARS and m.endswith("...") for m in meanings)
    assert "Meanings longer than 60 characters" in out.splitlines()[-1]


def test_t1121_too_long_leaves_out_meaning_then_is_an_error_never_a_cut_table(tmp_path, monkeypatch):
    monkeypatch.setattr(pt, "lookup", lambda config, name: big_record())
    full = pt.fields_table(config_with_limit(tmp_path, 12000), "*MAT_024")
    short = pt.fields_table(config_with_limit(tmp_path, len(full) - 1), "*MAT_024")
    assert len(short) < len(full) and "| Meaning" not in short and "Meaning column is left out" in short
    assert len([r for r in short.splitlines() if re.match(r"\| F\d", r)]) == 36
    with pytest.raises(ToolError, match="more than execution.max_output_chars"):
        pt.fields_table(config_with_limit(tmp_path, 500), "*MAT_024")



@pytest.mark.parametrize("message, keyword", [
    ("Show the fields of *MAT_024 with their units and source.", "*MAT_024"),
    ("fields of *mat_024", "*MAT_024"),
    ("List the cards of *SECTION_SHELL", "*SECTION_SHELL"),
    ("What are the units of *MAT_PIECEWISE_LINEAR_PLASTICITY?", "*MAT_PIECEWISE_LINEAR_PLASTICITY"),
    ("*MAT_024 parameters", "*MAT_024"),
])
def test_t113_a_fields_request_for_one_keyword_is_a_direct_answer(message, keyword):
    assert pt.fields_request(message) == {"keyword_name": keyword}


@pytest.mark.parametrize("message", [
    "hello", "Explain *MAT_024.", "Show the fields of *MAT_024 and *SECTION_SHELL.",
    "Write a PyDyna script shell_part.py that builds a deck with one shell part: steel *MAT_024, 1.5 mm shells.",
    "Check these *SECTION_SHELL values: T1=1.5", "Which material model for aluminium extrusions? fields please",
    "Show the fields of MAT_024",  # no * : the models decide
    "Show *MAT_024 for steel",  # one keyword, no fields word
    "Write a script that sets the fields of *MAT_024",  # fields word and one keyword, but a script request
    "Check the parameters of *SECTION_SHELL: T1=1.5", "Which fields of *MAT_024 should I set?",
])
def test_t113_other_requests_stay_with_the_models(message):
    assert pt.fields_request(message) is None


def test_t113_the_fields_question_is_answered_with_no_model_call(config):
    question = "Show the fields of *MAT_024 with their units and source."
    top = FakeModel([])  # any model call fails
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, [PYDYNA], config, models=lambda spec, parent: FakeModel([])))
    lines, shown = [], []
    assert asyncio.run(answer(rt, question, lines.append, show_answer=shown.append))
    expected = ("PyDyna/Keyword answered directly with keyword_fields (Champion ran the tool on your message; "
                f"no model was used):\n{pt.fields_table(config, '*MAT_024')}")
    assert lines[0] == '          [PyDyna/Keyword] -> keyword_fields({"keyword_name": "*MAT_024"})'
    assert lines[lines.index("champion>") + 1] == expected and shown == [] and top.calls == []
    assert any(line.startswith("  [0 tokens, 0 model call(s)]") for line in lines)  # CR-24.11: + answer record
    assert [(r["tool"], r["agent"], r["decision"]) for r in rt.audit.recent(5)] == [
        ("keyword_fields", "PyDyna/Keyword", "allow")]
    assert KEYWORD.direct_answers[0].tool == "keyword_fields" and check_spec(PYDYNA) == []
