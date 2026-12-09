"""T1.5a-M0.3 (AM2, AM3): run_model_script on a deck tree - Champion binds the readable include files, the script
reads only those, result.json is checked, missing / unauthorized includes are reported by Champion."""

import asyncio
import json
from pathlib import Path

from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.specialists.pydyna.model_run import run_model_script
from model_fixture import build
from test_m3_scripts import context, make, runs, yes

SCRIPT = (Path(__file__).parent / "m0_materials_script.py").read_text()


def call(ctx, path, inputs):
    raw = json.dumps({"path": path, "inputs": inputs})
    return asyncio.run(run_model_script.on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name="run_model_script", tool_call_id="t", tool_arguments=raw), raw))


def setup(tmp_path, script=SCRIPT, approver=True):
    model, secret, work, level, expected = build(tmp_path)
    config, work = make(tmp_path, {"review": False})
    asked = []
    ctx = context(config, approver=yes(asked) if approver else None)
    ctx.level = level.with_rights(working="edit")
    (work / "extract_materials.py").write_text(script)
    return ctx, work, model, secret, expected, asked


def test_materials_with_ids_keywords_and_source_files(tmp_path):
    ctx, work, model, secret, expected, asked = setup(tmp_path)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "Run: PASSED" in out and "result.json: valid (contract 1.0)" in out, out
    result = json.loads((runs(work)[-1] / "result.json").read_text())
    found = {m["id"]: (m["keyword"], str(Path(m["file"]).relative_to(model))) for m in result["results"]["materials"]}
    assert found == expected                                   # every material of the readable files, nothing else
    assert 6 not in found                                      # the unauthorized include's material is absent
    assert "NOT READ [missing]: missing_file.k" in out and f"NOT READ [not authorized]: {secret / 'hidden.k'}" in out
    assert "INCOMPLETE" in out and len(asked) == 1 and str(model / "sub" / "mats.k") in asked[0].paths
    record = json.loads((runs(work)[-1] / "run.json").read_text())
    assert any("NOT READ" in line for line in record["champion_lines"])


def test_a_script_reading_the_unauthorized_include_is_stopped(tmp_path):
    ctx, work, model, secret, *_ = setup(tmp_path)
    script = ("import json, os\nroot = json.load(open('model_files.json'))['root']\n"
              "name = os.path.join(os.path.dirname(os.path.dirname(root)), 'restri' + 'cted', 'hidden.k')\n" +
              "try:\n    open(name).read()\n    print('READ IT')\nexcept PermissionError as e:\n    print('STOPPED', e)\n"
              "json.dump({'schema_version':'1.0','status':'success','inputs':{},'method':'x','results':{}}, "
              "open('result.json','w'))\n")
    (work / "peek.py").write_text(script)
    out = call(ctx, "peek.py", [f"model={model / 'main.k'}"])
    assert "STOPPED Champion guard" in out and "READ IT" not in out


def test_a_readable_but_unbound_file_is_stopped_too(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    (model / "extra.k").write_text("*KEYWORD\n")       # readable for the user, not in the include tree
    script = ("import json, os\nname = os.path.join(os.path.dirname(json.load(open('model_files.json'))['root']), "
              "'extra.k')\ntry:\n    open(name).read()\n    print('READ IT')\nexcept PermissionError:\n    print('STOPPED')\n"
              "json.dump({'schema_version':'1.0','status':'success','inputs':{},'method':'x','results':{}}, "
              "open('result.json','w'))\n")
    (work / "peek2.py").write_text(script)
    assert "STOPPED" in call(ctx, "peek2.py", [f"model={model / 'main.k'}"])


def test_without_result_json_the_run_fails(tmp_path):
    ctx, work, model, *_ = setup(tmp_path, script='print("no result")\n')
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "result.json: MISSING" in out and "Run: FAILED" in out


def test_invalid_result_json_and_self_verification_fail(tmp_path):
    bad = ('import json\njson.dump({"schema_version": "2.0", "status": "success", "inputs": {}, "method": "m", '
           '"results": {}, "verification": {"engineering_verified": True}}, open("result.json", "w"))\n')
    ctx, work, model, *_ = setup(tmp_path, script=bad)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "schema_version must be one of 1.0" in out and "engineering_verified cannot be set" in out
    assert "Run: FAILED" in out


def test_only_the_model_input_and_a_readable_root(tmp_path):
    ctx, work, model, secret, *_ = setup(tmp_path)
    assert "takes one input, model=" in call(ctx, "extract_materials.py", [f"deck={model / 'main.k'}"])
    out = call(ctx, "extract_materials.py", [f"model={secret / 'hidden.k'}"])
    assert out.startswith("Not run: an input") and runs(work) == []


def test_the_three_run_limit_holds(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    for _ in range(3):
        call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "already run 3 script(s)" in call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
