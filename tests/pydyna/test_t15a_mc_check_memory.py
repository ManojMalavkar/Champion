"""T1.5a-MC6 / T8.5a: optional check-run history in memory. Memory off: checking is the same and nothing is
stored. Memory on: one row per run with fingerprint and the three statuses; a recheck is a second row with a new
fingerprint. A broken history never fails a check and the run folder keeps the evidence."""

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from types import SimpleNamespace

import yaml

from champion.core.config import load_config
from champion.memory.checks import CheckHistory, render_runs, run_entry
from champion.memory.commands import memory_command
from champion.memory.hook import MemoryHook
from sandbox_mode import SANDBOX
from test_m3_scripts import context, runs
from test_t15a_mc_correction import PARTS, SCRIPT, call, correction


def make(tmp_path, memory: bool):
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
    config = load_config(tmp_path / "config" / "config.yaml", env={}, cwd=tmp_path)
    ctx = context(config, approver=lambda request: True)
    ctx.recent_model_files.append(str(work / "car" / "main.k"))
    if memory:
        ctx.memory = MemoryHook(config, work, session_id="S1")
    ctx.user_request = "Check car/main.k for parts without a defined material and fix them."  # CR-12 word for word
    return ctx, work, tmp_path / "user-memory" / "checks.sqlite3"


def check(ctx, work):
    return call(ctx, "run_model_script", {"path": "check_part_materials.py",
                                          "inputs": [f"model={work / 'car' / 'main.k'}"]})


def test_memory_off_stores_nothing_and_checks_the_same(tmp_path):
    ctx, work, database = make(tmp_path, memory=False)
    out = check(ctx, work)
    assert "part-material-defined [FAILED]" in out and "Run: PASSED" in out
    assert "Check history" not in out and not database.exists() and not database.parent.exists()


def test_memory_on_records_the_check_and_the_recheck(tmp_path):
    ctx, work, database = make(tmp_path, memory=True)
    first = check(ctx, work)
    assert "Check history (memory): run #1 recorded" in first
    edited = call(ctx, "model_edit", correction(work))
    assert edited.startswith("Edited ") and "Check history (memory): correction linked to check run #1" in edited
    second = check(ctx, work)
    assert "Check history (memory): run #2 recorded" in second
    assert stat.S_IMODE(os.stat(database).st_mode) == 0o600
    rows = ctx.memory.checks.runs(str(work / "car" / "main.k"))
    assert [r["id"] for r in rows] == [2, 1] and rows[0]["fingerprint"] != rows[1]["fingerprint"]
    assert rows[1]["results"][0]["outcome"] == "failed" and rows[0]["results"][0]["outcome"] == "passed"
    assert all(r["execution"] == "passed" and r["result_schema"] == "valid" and r["engineering"] == "not verified"
               and r["identity_complete"] == 1 for r in rows)
    assert Path(rows[0]["run_folder"]) == runs(work)[-1] and rows[0]["result_sha256"]
    [link] = rows[1]["links"]  # the correction belongs to the run that found it (T1.5a-MC-W: structured record)
    parts = work / "car" / "inc" / "parts.k"
    record = json.loads(link["ref"])
    assert link["kind"] == "correction" and record["file"] == str(parts) and record["source_check"]
    assert record["after_sha256"] == hashlib.sha256(parts.read_bytes()).hexdigest() and re.fullmatch(r"\d+", str(record["change_id"]))
    assert rows[0]["links"] == [{"kind": "after_correction", "ref": record["correction_id"]},
                                {"kind": "recheck_of", "ref": "1"}]  # linked, not edited
    assert rows[0]["workspace"] == str(work) and rows[0]["owner"].startswith("local:")
    assert rows[0]["request_text"].startswith("Check car/main.k for parts")
    shown = memory_command(SimpleNamespace(context=ctx), f"checks {work / 'car' / 'main.k'}")
    assert "recheck of #1" in shown
    assert "#2 " in shown and "#1 " in shown and "[FAILED]" in shown and "[PASSED]" in shown and "evidence: " in shown


def test_a_broken_history_never_fails_the_check(tmp_path):
    ctx, work, database = make(tmp_path, memory=True)
    database.parent.mkdir(parents=True)
    database.write_bytes(b"this is not a database" * 100)
    out = check(ctx, work)
    assert "Run: PASSED" in out and "part-material-defined [FAILED]" in out
    assert "Check history (memory): NOT recorded" in out and ctx.memory.problems
    run = runs(work)[-1]
    assert {"run.json", "result.json", "model_files.json", "run.log"} <= {p.name for p in run.iterdir()}
    assert json.loads((run / "run.json").read_text())["passed"] is True


def test_an_unexpected_memory_error_never_fails_the_check(tmp_path):
    ctx, work, database = make(tmp_path, memory=True)

    def broken(*args, **kwargs):
        raise RuntimeError("disk on fire")
    ctx.memory.check_run = broken
    out = check(ctx, work)
    assert "Run: PASSED" in out and "Check history (memory): NOT recorded" in out
    assert any("disk on fire" in p for p in ctx.memory.problems)


def test_a_failed_run_is_recorded_with_its_error(tmp_path):
    ctx, work, database = make(tmp_path, memory=True)
    (work / "check_part_materials.py").write_text("raise SystemExit('model reader broke on line 7')\n")
    out = check(ctx, work)
    assert "Run: FAILED" in out and "Check history (memory): run #1 recorded" in out
    row = ctx.memory.checks.runs()[0]
    assert row["execution"] == "failed" and row["result_schema"] == "not_checked" and row["checks"] == 0
    assert row["error"].startswith("exit code 1") and "model reader broke on line 7" in row["error"]
    assert row["engineering"] == "not verified" and row["fingerprint"]  # identity kept for the failed run too


def test_a_broken_history_never_changes_a_failed_run(tmp_path):
    ctx, work, database = make(tmp_path, memory=True)
    (work / "check_part_materials.py").write_text("raise SystemExit(3)\n")

    def broken(*args, **kwargs):
        raise RuntimeError("disk on fire")
    ctx.memory.check_run = broken
    out = check(ctx, work)
    assert "Run: FAILED" in out and "Check history (memory): NOT recorded" in out


def test_an_invalid_result_is_recorded_as_invalid_without_checks(tmp_path):
    ctx, work, database = make(tmp_path, memory=True)
    (work / "check_part_materials.py").write_text("print('no result')\n")
    out = check(ctx, work)
    assert "Run: FAILED" in out and "run #1 recorded" in out
    row = ctx.memory.checks.runs()[0]
    assert row["execution"] == "passed" and row["result_schema"] == "missing" and row["checks"] == 0


def test_run_entry_and_render_without_identity(tmp_path):
    entry = run_entry({"script": "/w/s.py", "sha256": "ab" * 32, "run_folder": str(tmp_path), "exit_code": 1,
                       "inputs": {"model": {"path": "/m/main.k"}}}, None, "missing")
    assert entry["model_root"] == "/m/main.k" and entry["fingerprint"] is None and entry["execution"] == "failed"
    assert entry["identity_gaps"] == "no identity recorded" and entry["identity_complete"] is False
    history = CheckHistory(tmp_path / "h" / "checks.sqlite3")
    assert history.runs() == [] and render_runs([]) == "No model checks recorded yet."
    history.record(entry)
    assert "no fingerprint (INCOMPLETE)" in render_runs(history.runs())
    assert stat.S_IMODE(os.stat(tmp_path / "h").st_mode) == 0o700
