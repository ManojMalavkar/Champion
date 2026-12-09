"""CR-24.3 (AM5 round 1, Linux 9 Dec 2026): "Run the PyDyna script model_extract_materials.py" went to Code, which
then explored the model files itself (410499 tokens, InternalServerError). Model scripts run only on Model; Code
does not read engineering model files."""

import asyncio
import json

import pytest
from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.agents.orchestrator import route_choice
from champion.specialists.pydyna import CODE, MODEL, PYDYNA
from champion.specialists.pydyna.tools import CODE_READ, pydyna_run_findings_cr24
from test_m3_scripts import context, make

MEMBERS = [(m.tool_name, m.route_patterns) for m in PYDYNA.members if m.route_patterns]
NAMES = {m.tool_name for m in PYDYNA.members}


@pytest.mark.parametrize("text", ["Run the PyDyna script model_extract_materials.py",
                                  "run model_materials.py on /data/am5/model/main.k",
                                  "execute the python script model_part_material_check.py"])
def test_a_model_script_run_goes_to_model(text):
    assert route_choice(text, MEMBERS, NAMES) == MODEL.tool_name


def test_other_runs_keep_their_routes():
    assert route_choice("Run energies.py", MEMBERS, NAMES) == "pydyna_dpf_core_agent"
    assert route_choice("run the pydyna script shell_deck.py", MEMBERS, NAMES) == CODE.tool_name


def test_run_pydyna_script_refuses_a_model_script_with_the_reason():
    text = "import json\nfiles = json.load(open('model_files.json'))\n"
    [finding] = pydyna_run_findings_cr24(text)
    assert finding.level == "error" and "run_model_script on the Model sub-agent" in finding.message


def read(ctx, path):
    raw = json.dumps({"path": str(path)})
    return asyncio.run(CODE_READ.on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name="filesystem_read", tool_call_id="t", tool_arguments=raw), raw))


def test_code_cannot_read_model_files_but_can_read_scripts_and_its_run_decks(tmp_path):
    config, work = make(tmp_path)
    ctx = context(config)
    models = (tmp_path / "models").resolve()
    models.mkdir()
    (models / "main.k").write_text("*KEYWORD\n*END\n")
    ctx.level = ctx.level.with_folder(models, "read")
    out = read(ctx, models / "main.k")
    assert out.startswith("BLOCKED: the Code sub-agent does not read engineering model files")
    (work / "deck.py").write_text("print(1)\n")
    assert "print(1)" in read(ctx, work / "deck.py")
    run = work / "champion_runs" / "r1"
    run.mkdir(parents=True)
    (run / "out.k").write_text("*KEYWORD\n*END\n")
    assert "*KEYWORD" in read(ctx, run / "out.k")


def test_instructions():
    assert "never run model_*.py scripts" in CODE.instructions
    assert "name starts with model_" in MODEL.instructions and "every run of a\n  model_*.py script" in PYDYNA.instructions
