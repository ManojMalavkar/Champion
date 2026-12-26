"""T1.5a-MC-W P3 (decision 5): /undo reverses the model correction but keeps the run folders that the check
history (or this chat's correction record) references - the evidence stays verifiable; unreferenced script run
folders keep their existing cleanup."""

import hashlib
from types import SimpleNamespace

from champion.memory.commands import memory_command
from champion.tools.changes import undo
from test_m3_scripts import runs
from test_mcw_correction_history import check, make, session
from test_t15a_mc_correction import PARTS, call, correction


def numbers(ctx):
    return [c["number"] for c in ctx.audit.session_changes() if c["action"] != "undone" and not c["undone_by"]]


def test_undo_keeps_referenced_run_folders_and_restores_the_model(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    call(ctx, "model_edit", {**correction(work), "source_run": "1"})
    check(ctx, work)
    folders = runs(work)
    hashes = [hashlib.sha256((f / "result.json").read_bytes()).hexdigest() for f in folders]
    reports = [undo(ctx, n) for n in reversed(numbers(ctx))]
    text = "\n".join(reports)
    assert (work / "car" / "inc" / "parts.k").read_text() == PARTS                  # the correction is undone
    assert "kept - evidence of check run #2" in text and "kept - evidence of check run #1" in text, text
    assert runs(work) == folders and all(f.is_dir() for f in folders)                # evidence still there
    assert [hashlib.sha256((f / "result.json").read_bytes()).hexdigest() for f in folders] == hashes
    rows = ctx.memory.checks.runs(str(work / "car" / "main.k"))
    assert [r["result_sha256"] for r in reversed(rows)] == hashes                     # hashes verify
    shown = memory_command(SimpleNamespace(context=ctx), f"checks {work / 'car' / 'main.k'}")
    assert shown.count("(evidence present)") == 2, shown
    later, _ = session(config, work, "S2")                                            # restart: history intact
    assert len(later.memory.checks.runs(str(work / "car" / "main.k"))) == 2
    assert later.memory.checks.corrections(str(work / "car" / "main.k"))


def test_memory_off_keeps_the_source_check_of_a_correction_removes_other_run_folders(tmp_path):
    config, work = make(tmp_path, memory=False)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    source = runs(work)[0]
    call(ctx, "model_edit", {**correction(work), "source_run": str(source)})
    check(ctx, work)
    recheck = [f for f in runs(work) if f != source][0]
    text = "\n".join(undo(ctx, n) for n in reversed(numbers(ctx)))
    assert source.is_dir() and "kept - evidence of correction" in text, text
    assert not recheck.exists() and "removed" in text                                 # existing cleanup
    assert (work / "car" / "inc" / "parts.k").read_text() == PARTS


def test_memory_shows_missing_or_changed_evidence(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    check(ctx, work)
    first, second = runs(work)
    (first / "result.json").unlink()
    (second / "result.json").write_text("{}")
    shown = memory_command(SimpleNamespace(context=ctx), f"checks {work / 'car' / 'main.k'}")
    assert "(evidence MISSING)" in shown and "(evidence CHANGED" in shown, shown
