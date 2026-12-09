"""T1.5a AM5 kit (9 Dec 2026): the acceptance model's expected answers are checked here by independent means, so a
Linux PASS / FAIL compares Champion with correct values. The kit is never given to Champion."""

import asyncio
import importlib.util
import json
import re
from pathlib import Path
from types import SimpleNamespace

from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.agents.orchestrator import route_choice
from champion.specialists.pydyna import MODEL, PYDYNA
from champion.specialists.pydyna.model_files import model_tree
from champion.specialists.pydyna.model_run import run_model_script
from test_m3_scripts import context, make, runs, yes

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("am5", ROOT / "acceptance" / "am5.py")
am5 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(am5)


def build(tmp_path):
    am5.make(tmp_path / "am5")
    folder = (tmp_path / "am5").resolve()
    config, work = make(tmp_path, {"review": False})
    asked = []
    ctx = context(config, approver=yes(asked))
    ctx.level = ctx.level.with_folder(folder / "model", "read")
    return ctx, work, folder


def test_the_hierarchy_in_expected_json_is_what_champion_finds(tmp_path):
    ctx, work, folder = build(tmp_path)
    model = folder / "model"
    files = model_tree(ctx, str(model / "main.k"))
    got = []
    for f in files:
        name = f.name if f.status in ("missing", "not authorized") else str(Path(f.path).relative_to(model))
        got.append({"file": name, "included_by": str(Path(f.included_by).relative_to(model)) if f.included_by else "",
                    "status": f.status})
    expected = [{k: h[k] for k in ("file", "included_by", "status")} for h in am5.EXPECTED["hierarchy"]]
    assert got == expected


def test_the_expected_materials_agree_with_an_independent_run(tmp_path):
    ctx, work, folder = build(tmp_path)
    (work / "check.py").write_text((ROOT / "pydyna" / "m0_materials_script.py").read_text())
    raw = json.dumps({"path": "check.py", "inputs": [f"model={folder / 'model' / 'main.k'}"]})
    out = asyncio.run(run_model_script.on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name="run_model_script", tool_call_id="t", tool_arguments=raw), raw))
    assert "Run: PASSED" in out
    result = json.loads((runs(work)[-1] / "result.json").read_text())
    model = folder / "model"
    found = sorted((m["id"], m["keyword"], str(Path(m["file"]).relative_to(model))) for m in result["results"]["materials"])
    assert found == sorted((m["id"], m["keyword"], m["file"]) for m in am5.EXPECTED["materials"])
    record = json.loads((runs(work)[-1] / "run.json").read_text())
    hints = am5.hints(result, record["champion_lines"], model)
    assert hints[0].startswith("materials: 6/6") and "Champion's INCOMPLETE line present" in "\n".join(hints)


def test_the_expected_undefined_references_by_a_second_method():
    defined = {int(m["id"]) for m in am5.EXPECTED["materials"]}
    parts = []
    for rel in ("parts.k", "lib/lib_parts.k"):
        lines = am5.FILES[rel].splitlines()
        for i, line in enumerate(lines):
            if line.upper().startswith("*PART"):
                card = next(l for l in lines[i + 2:] if not l.startswith("$"))
                fields = card.split(",") if "," in card else re.findall(r".{1,10}", card)
                parts.append((int(fields[0]), int(fields[2]), rel))
    undefined = [{"part": p, "mid": m, "file": f} for p, m, f in parts if m not in defined]
    assert undefined == am5.EXPECTED["undefined_material_references"]


def test_the_questions_route_to_the_model_sub_agent(tmp_path):
    from champion.specialists.registry import load_builtin_specialists, registered_specialists
    load_builtin_specialists()
    specs = registered_specialists()
    top = [(s.tool_name, s.route_patterns) for s in specs if s.route_patterns]
    members = [(m.tool_name, m.route_patterns) for m in PYDYNA.members if m.route_patterns]
    for question in am5.QUESTIONS.values():
        text = question.format(root="/data/am5/model/main.k")
        assert route_choice(text, top, {s.tool_name for s in specs}) == PYDYNA.tool_name, text
        assert route_choice(text, members, {m.tool_name for m in PYDYNA.members}) == MODEL.tool_name, text


def test_the_answers_are_outside_the_granted_folder_and_evidence_is_collected(tmp_path):
    ctx, work, folder = build(tmp_path)
    assert not (folder / "model" / "expected.json").exists() and (folder / "expected" / "expected.json").is_file()
    assert ctx.level.right_for(folder / "expected" / "expected.json", work) == "none"
    (work / "check.py").write_text((ROOT / "pydyna" / "m0_materials_script.py").read_text())
    raw = json.dumps({"path": "check.py", "inputs": [f"model={folder / 'model' / 'main.k'}"]})
    asyncio.run(run_model_script.on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name="run_model_script", tool_call_id="t", tool_arguments=raw), raw))
    am5.evidence(folder, work, "2000-01-01T00:00", None)
    report = (folder / "evidence" / "AM5_EVIDENCE.md").read_text()
    assert "## Run 1:" in report and "HINTS" in report and "NOT READ [not authorized]" in report
    assert any((p / "check.py").is_file() and (p / "result.json").is_file() and (p / "run.log").is_file()
               for p in (folder / "evidence").iterdir() if p.is_dir())
