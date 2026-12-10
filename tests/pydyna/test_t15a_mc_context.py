"""T1.5a-MC D-MC6: model context only from trusted sources (the user's own words, configured path patterns);
conflicts and missing program / release / variant / iteration are said and asked for, never guessed; the check
runs anyway (D-MC8) and the known values reach run.json and the check history."""

import json

import pytest
import yaml

from champion.core.config import ConfigError, load_config
from champion.engineering.context import describe_context, infer_context, pattern_problems
from champion.memory.hook import MemoryHook
from sandbox_mode import SANDBOX
from test_m3_scripts import context, runs
from test_t15a_mc_correction import PARTS, SCRIPT, call

PATTERN = r"/(?P<program>P\d+)/(?P<release>R\d+)/it(?P<iteration>\d+)/"


def test_words_of_the_user_and_path_patterns():
    found = infer_context("/data/P84/R06/it3/main.k", "Check release R06 for variant: base.", [PATTERN])
    assert found["values"] == {"release": "R06", "variant": "base", "program": "P84", "iteration": "3"}
    assert found["sources"]["release"] == "your request, path pattern 1" and found["missing"] == []


def test_ordinary_words_are_not_values():
    found = infer_context("/m/main.k", "Is this the release of the program we use? Which variant is it?", [])
    assert found["values"] == {} and found["missing"] == ["program", "release", "variant", "iteration"]


def test_a_conflict_is_not_resolved_by_guessing():
    found = infer_context("/data/P84/R06/it3/main.k", "check release R07", [PATTERN])
    assert "release" not in found["values"] and found["conflicts"]["release"] == ["R07 (your request)",
                                                                                   "R06 (path pattern 1)"]
    lines = describe_context(found)
    assert any(line.startswith("Model context CONFLICT: release is R07 (your request) or R06") for line in lines)
    assert "release" not in found["missing"]  # in conflict, not missing


def test_bad_patterns_are_config_errors(tmp_path):
    assert pattern_problems([r"/(?P<colour>\w+)/"]) == ["pattern 1: unknown context dimension 'colour'"]
    data = {"llm": {"model_id": "m"}, "pydyna": {"model_context_patterns": ["(unclosed"]}}
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(data))
    with pytest.raises(ConfigError, match="model_context_patterns: pattern 1 is not a valid regular expression"):
        load_config(tmp_path / "config.yaml", env={}, cwd=tmp_path)


def make(tmp_path, request, patterns=()):
    work = (tmp_path / "work").resolve()
    model = work / "P84" / "R06" / "it3"
    (model / "inc").mkdir(parents=True)
    (model / "main.k").write_text("*KEYWORD\n*INCLUDE\ninc/parts.k\n*MAT_ELASTIC\n1,7.85e-9,210000.,0.3\n*END\n")
    (model / "inc" / "parts.k").write_text(PARTS)
    (work / "check_part_materials.py").write_text(SCRIPT)
    data = {"llm": {"model_id": "m"},
            "execution": {"working_directory": str(work), "scripts": {"sandbox": SANDBOX, "review": False}},
            "memory": {"enabled": True, "user_root": str(tmp_path / "user-memory")},
            "pydyna": {"model_context_patterns": list(patterns)}}
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    config = load_config(tmp_path / "config" / "config.yaml", env={}, cwd=tmp_path)
    ctx = context(config, approver=lambda request: True)
    ctx.memory = MemoryHook(config, work, session_id="S1")
    ctx.user_request = request
    ctx.recent_model_files.append(str(model / "main.k"))
    out = call(ctx, "run_model_script", {"path": "check_part_materials.py", "inputs": [f"model={model / 'main.k'}"]})
    return ctx, work, out


def test_the_check_reports_and_records_the_context(tmp_path):
    ctx, work, out = make(tmp_path, "Check variant: base for parts without a material.", [PATTERN])
    assert "Model context (Champion): variant base (from your request), program P84 (from path pattern 1)" in out
    assert "Model context NOT ESTABLISHED" not in out and "Run: PASSED" in out
    facts = json.loads((runs(work)[-1] / "run.json").read_text())["input_facts"]["model_context"]
    assert facts["values"] == {"variant": "base", "program": "P84", "release": "R06", "iteration": "3"}
    row = ctx.memory.checks.runs()[0]
    assert json.loads(row["context"]) == {"iteration": "3", "preprocessor": "PyDyna", "program": "P84",
                                          "release": "R06", "solver": "LS-DYNA", "variant": "base"}


def test_missing_context_is_said_and_the_check_still_runs(tmp_path):
    ctx, work, out = make(tmp_path, "Check this model for parts without a material.")
    assert "Model context (Champion): none" in out
    assert "Model context NOT ESTABLISHED: program, release, variant, iteration - ask the user; never guess" in out
    assert "part-material-defined [FAILED]" in out and "Engineering verification: NOT VERIFIED" in out
    assert json.loads(ctx.memory.checks.runs()[0]["context"]) == {"preprocessor": "PyDyna", "solver": "LS-DYNA"}


def test_the_model_agent_is_told_to_ask():
    from champion.specialists.pydyna import MODEL
    assert "NOT ESTABLISHED or in CONFLICT, ask the user" in MODEL.instructions
