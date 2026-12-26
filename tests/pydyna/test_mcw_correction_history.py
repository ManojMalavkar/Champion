"""T1.5a-MC-W P1/P2 (F1, F9, decisions 3-4): a correction is a structured record (run_links kind correction)
linked to the check that proposed it - validated against that check's result.json and the model it saw - or
recorded as "no source check"; a later check of the corrected model links to the original check across
sessions (restart) by the correction chain, never by the path alone; ambiguity is reported, not guessed."""

import hashlib
import json

import yaml

from champion.core.config import load_config
from champion.memory.hook import MemoryHook
from sandbox_mode import SANDBOX
from test_m3_scripts import context, runs
from test_t15a_mc_correction import PARTS, SCRIPT, call, correction

REQUEST = "Check car/main.k for parts without a defined material and fix them."


def make(tmp_path, memory=True):
    work = (tmp_path / "work").resolve()
    (work / "car" / "inc").mkdir(parents=True)
    (work / "car" / "main.k").write_text("*KEYWORD\n*INCLUDE\ninc/parts.k\n*MAT_ELASTIC\n1,7.85e-9,210000.,0.3\n*END\n")
    (work / "car" / "inc" / "parts.k").write_text(PARTS)
    (work / "check_part_materials.py").write_text(SCRIPT)
    data = {"llm": {"model_id": "m"},
            "execution": {"working_directory": str(work), "scripts": {"sandbox": SANDBOX, "review": False}},
            "memory": {"enabled": memory, "user_root": str(tmp_path / "user-memory")}}
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    return load_config(tmp_path / "config" / "config.yaml", env={}, cwd=tmp_path), work


def session(config, work, sid, request=REQUEST, answers=None):
    """A Champion session (a restart = a new session on the same memory)."""
    asked, given = [], list(answers or [])

    def approver(request):
        asked.append(request)
        return given.pop(0) if request.tool == "file_edit" and given else True
    ctx = context(config, approver=approver)
    ctx.recent_model_files.append(str(work / "car" / "main.k"))
    if config.get("memory.enabled"):
        ctx.memory = MemoryHook(config, work, session_id=sid)
    ctx.user_request = request
    return ctx, asked


def check(ctx, work, **extra):
    return call(ctx, "run_model_script", {"path": "check_part_materials.py",
                                          "inputs": [f"model={work / 'car' / 'main.k'}"], **extra})


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_correction_is_a_structured_record_linked_to_its_source_check(tmp_path):
    config, work = make(tmp_path)
    ctx, asked = session(config, work, "S1")
    assert "run #1 recorded" in check(ctx, work)
    parts = work / "car" / "inc" / "parts.k"
    before = sha(parts)
    out = call(ctx, "model_edit", {**correction(work), "source_run": "1"})
    assert out.startswith("Edited "), out
    assert "source check run #1" in out and "Check history (memory): correction linked to check run #1" in out
    [record] = ctx.memory.checks.corrections(str(work / "car" / "main.k"))
    assert record["correction_id"].startswith("corr-") and record["correction_id"] in out
    assert record["source_run"] == 1 and record["source_check"] == "part-material-defined"
    assert record["file"] == str(parts) and record["before_sha256"] == before and record["after_sha256"] == sha(parts)
    assert record["approval"]["decision"] == "approved" and record["approval"]["at"]
    assert record["change_id"] == int(out.split("Change #")[1].split(" ")[0])
    assert len([a for a in asked if a.tool == "file_edit"]) == 1          # still asked, as every model change


def test_source_check_must_propose_exactly_this_correction(tmp_path):
    config, work = make(tmp_path)
    ctx, asked = session(config, work, "S1")
    check(ctx, work)
    out = call(ctx, "model_edit", {**correction(work), "new_text": "2,1,7", "source_run": "1"})
    assert out.startswith("BLOCKED") and "does not propose" in out, out
    assert (work / "car" / "inc" / "parts.k").read_text() == PARTS and not [a for a in asked if a.tool == "file_edit"]


def test_source_check_is_refused_when_the_model_changed_since(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    (work / "car" / "main.k").write_text((work / "car" / "main.k").read_text().replace("*END", "$ edited\n*END"))
    out = call(ctx, "model_edit", {**correction(work), "source_run": "1"})
    assert out.startswith("BLOCKED") and "changed since check run #1" in out, out
    assert (work / "car" / "inc" / "parts.k").read_text() == PARTS


def test_a_correction_without_a_source_check_is_recorded_as_such(tmp_path):
    config, work = make(tmp_path)
    ctx, asked = session(config, work, "S1", request="In car/inc/parts.k set the MID of part 2 from 99 to 1.")
    out = call(ctx, "model_edit", correction(work))
    assert out.startswith("Edited ") and "no source check" in out, out
    [record] = ctx.memory.checks.corrections(str(work / "car" / "main.k"))
    assert record["source_run"] is None and record["approval"]["decision"] == "approved"
    assert len([a for a in asked if a.tool == "file_edit"]) == 1


def test_a_rejected_correction_changes_and_records_nothing(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1", answers=[False])
    check(ctx, work)
    out = call(ctx, "model_edit", {**correction(work), "source_run": "1"})
    assert "did not approve" in out and (work / "car" / "inc" / "parts.k").read_text() == PARTS
    assert ctx.memory.checks.corrections(str(work / "car" / "main.k")) == []


def test_check_restart_correct_restart_recheck_links_to_the_original_check(tmp_path):
    config, work = make(tmp_path)
    root = str(work / "car" / "main.k")
    first, _ = session(config, work, "S1")
    check(first, work)
    second, _ = session(config, work, "S2", request="Apply the proposed correction of the last check of car/main.k.")
    listed = call(second, "check_runs", {"model": root})
    assert "#1 " in listed and str(runs(work)[0] / "result.json") in listed and "current model: same" in listed
    assert "1 proposed correction" in listed, listed
    edited = call(second, "model_edit", {**correction(work), "source_run": "1"})
    assert "source check run #1" in edited
    third, _ = session(config, work, "S3", request="Check car/main.k again.")
    out = check(third, work)
    assert "run #2 recorded" in out and "recheck of check run #1" in out, out
    [record] = third.memory.checks.corrections(root)
    rows = third.memory.checks.runs(root)
    assert {"kind": "recheck_of", "ref": "1"} in rows[0]["links"]
    assert {"kind": "after_correction", "ref": record["correction_id"]} in rows[0]["links"]
    assert "current model: changed" in call(third, "check_runs", {"model": root}).split("#1 ")[1]


def test_the_same_path_alone_never_links_across_sessions(tmp_path):
    config, work = make(tmp_path)
    one, _ = session(config, work, "S1")
    check(one, work)
    two, _ = session(config, work, "S2")
    out = check(two, work)
    assert "recheck of" not in out
    assert two.memory.checks.runs(str(work / "car" / "main.k"))[0]["links"] == []


def test_recheck_intent_with_several_candidates_is_reported_and_explicit_choice_links(tmp_path):
    config, work = make(tmp_path)
    for sid in ("S1", "S2"):
        ctx, _ = session(config, work, sid)
        check(ctx, work)
    ctx, _ = session(config, work, "S3", request="Recheck car/main.k.")
    out = check(ctx, work)
    assert "recheck parent ambiguous" in out and "#2" in out and "#1" in out, out
    assert ctx.memory.checks.runs(str(work / "car" / "main.k"))[0]["links"] == []
    ctx, _ = session(config, work, "S4", request="Recheck car/main.k.")
    out = check(ctx, work, recheck_of=1)
    assert "recheck of check run #1" in out, out


def test_check_runs_without_memory_lists_the_run_folders(tmp_path):
    config, work = make(tmp_path, memory=False)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    listed = call(ctx, "check_runs", {"model": str(work / "car" / "main.k")})
    assert str(runs(work)[0] / "result.json") in listed and "memory is off" in listed, listed
