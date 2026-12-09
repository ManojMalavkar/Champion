"""T1.5a-MC5: finding -> proposed correction -> approved edit (model_edit, asks every time) -> recheck, with the
tools the Model sub-agent has. model_edit changes only files of the model the user named."""

import asyncio
import hashlib
import json
from pathlib import Path

from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.specialists.pydyna import MODEL
from champion.tools.changes import undo
from test_m3_scripts import context, make, runs

SCRIPT = (Path(__file__).parent / "mc_missing_material_script.py").read_text()
TOOLS = {tool.name: tool for tool in MODEL.tools}
PARTS = "*KEYWORD\n*PART\nbody\n1,1,1\n*PART\nbracket\n2,1,99\n*END\n"


def call(ctx, name, args):
    raw = json.dumps(args)
    return asyncio.run(TOOLS[name].on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name=name, tool_call_id="t", tool_arguments=raw), raw))


def setup(tmp_path, edit_answers):
    config, work = make(tmp_path, {"review": False})
    (work / "car" / "inc").mkdir(parents=True)
    (work / "car" / "main.k").write_text("*KEYWORD\n*INCLUDE\ninc/parts.k\n*MAT_ELASTIC\n1,7.85e-9,210000.,0.3\n*END\n")
    (work / "car" / "inc" / "parts.k").write_text(PARTS)
    (work / "check_part_materials.py").write_text(SCRIPT)
    asked, answers = [], list(edit_answers)

    def approver(request):
        asked.append(request)
        return answers.pop(0) if request.tool == "file_edit" else True  # script runs: yes
    ctx = context(config, approver=approver)
    ctx.recent_model_files.append(str(work / "car" / "main.k"))  # the user named the model (CR-23.7)
    return ctx, work, asked


def check(ctx, work):
    return call(ctx, "run_model_script", {"path": "check_part_materials.py",
                                          "inputs": [f"model={work / 'car' / 'main.k'}"]})


def fingerprint(out):
    return out.split("Model identity (Champion): fingerprint ")[1][:16]


def correction(work):
    parts = work / "car" / "inc" / "parts.k"
    return {"path": str(parts), "old_text": "2,1,99", "new_text": "2,1,1",
            "expected_sha256": hashlib.sha256(parts.read_bytes()).hexdigest()}


def test_finding_approved_correction_and_recheck(tmp_path):
    ctx, work, asked = setup(tmp_path, [True])
    before = check(ctx, work)
    assert "part-material-defined [FAILED]" in before and "1 proposed correction(s) (not applied)" in before, before
    assert (work / "car" / "inc" / "parts.k").read_text() == PARTS             # the check changed nothing
    out = call(ctx, "model_edit", correction(work))
    assert out.startswith("Edited "), out
    edit_prompts = [a for a in asked if a.tool == "file_edit"]
    assert len(edit_prompts) == 1 and "every model change needs your approval" in edit_prompts[0].note
    assert "+2,1,1" in edit_prompts[0].note.replace(" ", "")                    # the user saw the change itself
    after = check(ctx, work)
    assert "part-material-defined [PASSED]" in after and "Script runs in this task: 2 of 3" in after
    assert fingerprint(after) != fingerprint(before)                           # a new model revision
    record = json.loads((runs(work)[-1] / "run.json").read_text())
    assert record["input_facts"]["model_identity"]["complete"] is True
    number = int(out.split("Change #")[1].split(" ")[0])                     # the edit's own change number
    assert "restored" in undo(ctx, number) and (work / "car" / "inc" / "parts.k").read_text() == PARTS


def test_a_no_changes_nothing(tmp_path):
    ctx, work, asked = setup(tmp_path, [False])
    out = call(ctx, "model_edit", correction(work))
    assert "did not approve" in out and (work / "car" / "inc" / "parts.k").read_text() == PARTS


def test_model_edit_only_changes_files_of_the_named_model(tmp_path):
    ctx, work, asked = setup(tmp_path, [True, True, True])
    (work / "other.k").write_text("*KEYWORD\n*END\n")                         # a model file, not in the tree
    out = call(ctx, "model_edit", {"path": "other.k", "old_text": "*END", "new_text": "*END\n",
                                   "expected_sha256": hashlib.sha256(b"*KEYWORD\n*END\n").hexdigest()})
    assert out.startswith("BLOCKED: ") and "is not a readable file of the model the user named" in out
    out = call(ctx, "model_edit", {"path": "check_part_materials.py", "old_text": "import json",
                                   "new_text": "import json  # x", "expected_sha256": "0" * 64})
    assert out.startswith("BLOCKED: ") and "not an LS-DYNA model file" in out
    ctx.recent_model_files.clear()
    out = call(ctx, "model_edit", correction(work))
    assert out.startswith("BLOCKED: ") and "no model was named by the user" in out
    assert [a for a in asked if a.tool == "file_edit"] == []                  # refused before any prompt
    assert (work / "car" / "inc" / "parts.k").read_text() == PARTS
    denied = [r for r in ctx.audit.recent() if r["tool"] == "model_edit"]
    assert len(denied) == 3 and all(r["decision"] == "deny" for r in denied)


def test_the_model_agent_has_model_edit_and_no_other_model_writer():
    assert {"model_edit", "file_hash", "run_model_script", "model_files"} <= set(TOOLS)
    assert "model_edit" in MODEL.instructions and "Recheck" in MODEL.instructions
