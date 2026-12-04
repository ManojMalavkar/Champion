"""M3a: script runs - static check, approval bound to the hash, run folder, runtime guard, outputs."""

import json
import os
import sys

import pytest
import yaml

from champion.core.config import ConfigError, load_config
from champion.core.context import ChampionContext
from sandbox_mode import SANDBOX

from champion.execution import scripts
from champion.execution.scripts import Finding, ScriptRun, host_python, python_findings, run_script
from champion.policy.scope import PolicyDenied
from champion.policy.tool_policy import rule_for
from champion.storage.audit import AuditLog


def make(tmp_path, scripts_section=None):
    work = (tmp_path / "work").resolve()
    work.mkdir(parents=True, exist_ok=True)
    data = {"llm": {"model_id": "m"}, "execution": {"working_directory": str(work)}}
    data["execution"]["scripts"] = {"sandbox": SANDBOX, **(scripts_section or {})}  # M3e
    folder = tmp_path / "config"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.yaml").write_text(yaml.safe_dump(data))
    return load_config(folder / "config.yaml", env={}, cwd=tmp_path), work


def context(config, level="1.2", approver=None):
    ctx = ChampionContext.from_config(config, level=level, audit=AuditLog())
    ctx.approver = approver
    return ctx


def yes(asked):
    return lambda request: asked.append(request) or True


@pytest.fixture
def setup(tmp_path):
    config, work = make(tmp_path)
    asked = []
    ctx = context(config, approver=yes(asked))
    spec = ScriptRun("run_python_script", host_python(ctx))
    return ctx, work, asked, spec


def runs(work):
    root = work / "champion_runs"
    return sorted(root.iterdir()) if root.exists() else []


GOOD = """import csv
from pathlib import Path
with open("out.csv", "w", newline="") as handle:
    csv.writer(handle).writerows([["time", "value"], [0.0, 1.5], [0.1, 2.5]])
Path("sub").mkdir()
Path("sub/note.txt").write_text("hello\\n")
print("wrote out.csv")
"""


def test_an_approved_script_runs_in_its_own_run_folder_and_lists_what_it_wrote(setup):
    ctx, work, asked, spec = setup
    (work / "make_csv.py").write_text(GOOD)
    out = run_script(ctx, "make_csv.py", spec)
    assert len(asked) == 1 and asked[0].command_class == "check" and "SHA-256" in asked[0].note
    assert "static check: clean" in asked[0].note and "it may write only there" in asked[0].note
    [run] = runs(work)
    assert asked[0].cwd == str(run) and str(work / "make_csv.py") in asked[0].paths
    assert "exit code 0" in out and "wrote out.csv" in out and "Run: PASSED" in out
    assert "Files written in the run folder: out.csv, sub/note.txt" in out
    assert "out.csv: 3 lines; first 3:\ntime,value\n0.0,1.5\n0.1,2.5" in out
    assert (run / "out.csv").exists() and not (work / "out.csv").exists()
    assert (run / "make_csv.py").read_text() == GOOD and "wrote out.csv" in (run / "run.log").read_text()
    record = json.loads((run / "run.json").read_text())
    assert record["passed"] and record["exit_code"] == 0 and record["files"] == ["out.csv", "sub/note.txt"]
    assert record["sha256"] == scripts._sha(GOOD.encode()) and not (run / "tmp").exists()


@pytest.mark.parametrize("code, word", [
    ("import subprocess\nsubprocess.run(['ls'])\n", "import subprocess"),
    ("import os\nos.system('ls')\n", "os.system()"),
    ("from os import system as s\ns('ls')\n", "from os import system"),
    ("from pathlib import Path\nPath('x').unlink()\n", ".unlink()"),
    ("import shutil\nshutil.rmtree('/tmp/x')\n", "shutil.rmtree()"),
    ("eval('1+1')\n", "eval()"),
    ("import os\ngetattr(os, 'system')('ls')\n", "getattr(..., 'system')"),
    ("import ctypes\n", "import ctypes"),
    ("import importlib\nimportlib.import_module('os')\n", "import importlib"),
    ("import socket\n", "import socket"),
    ("def f(:\n", "syntax error"),
])
def test_the_static_check_refuses_before_any_prompt(setup, code, word):
    ctx, work, asked, spec = setup
    (work / "bad.py").write_text(code)
    out = run_script(ctx, "bad.py", spec)
    assert out.startswith("Not run: the static check found") and word in out and "Nothing was run." in out
    assert asked == [] and runs(work) == []


def test_allowed_code_has_no_findings():
    code = ("import os, csv, json, math\nfrom pathlib import Path\nprint(os.path.join('a', 'b'))\n"
            "text = Path(__file__).read_text()\nos.makedirs('out', exist_ok=True)\n")
    assert python_findings(code) == []
    assert python_findings("import socket\n", allow_network=True) == []


def test_the_guard_stops_writes_outside_the_run_folder_and_hidden_programs(setup):
    ctx, work, asked, spec = setup
    target = work / "outside.txt"
    (work / "escape.py").write_text(f"open({str(target)!r}, 'w').write('x')\n")
    out = run_script(ctx, "escape.py", spec)
    assert "Champion guard: writing" in out and "Run: FAILED" in out and not target.exists()
    (work / "hidden.py").write_text("import os\nos.__dict__['sys' + 'tem']('echo escaped')\n")  # passes the AST check
    out = run_script(ctx, "hidden.py", spec)
    assert "Champion guard: os.system is not allowed" in out and "escaped" not in out.split("[stderr]")[0]
    (work / "move.py").write_text(f"import os\nopen('a.txt', 'w').close()\nos.rename('a.txt', {str(work / 'b.txt')!r})\n")
    out = run_script(ctx, "move.py", spec)
    assert "Champion guard: os.rename" in out and not (work / "b.txt").exists()


def test_a_script_changed_after_approval_is_not_run(tmp_path):
    config, work = make(tmp_path)
    (work / "job.py").write_text(GOOD)

    def change_then_yes(request):
        (work / "job.py").write_text(GOOD + "print('changed')\n")
        return True

    ctx = context(config, approver=change_then_yes)
    with pytest.raises(Exception, match="changed after the check and approval"):
        run_script(ctx, "job.py", ScriptRun("run_python_script", host_python(ctx)))
    assert runs(work) == []


def test_declined_or_read_only_runs_nothing(tmp_path):
    config, work = make(tmp_path)
    (work / "job.py").write_text(GOOD)
    ctx = context(config, approver=lambda request: False)
    with pytest.raises(PolicyDenied, match="did not approve"):
        run_script(ctx, "job.py", ScriptRun("run_python_script", host_python(ctx)))
    assert runs(work) == []
    ctx = context(config, level="1.1", approver=lambda request: True)
    with pytest.raises(PolicyDenied, match="does not allow script runs"):
        run_script(ctx, "job.py", ScriptRun("run_python_script", host_python(ctx)))


def test_extra_checks_and_backend_limits(setup):
    ctx, work, asked, spec = setup
    (work / "job.py").write_text(GOOD)
    (work / "notes.txt").write_text("x")
    strict = ScriptRun("run_python_script", spec.backend, (lambda text: [Finding("error", 1, "track rule")],))
    assert "track rule" in run_script(ctx, "job.py", strict) and asked == []
    with pytest.raises(Exception, match="runs .py files only"):
        run_script(ctx, "notes.txt", spec)


def test_only_the_configured_environment_names_reach_the_run(setup, monkeypatch):
    ctx, work, asked, spec = setup
    monkeypatch.setenv("LD_LIBRARY_PATH", os.environ.get("LD_LIBRARY_PATH", "") or "/opt/lib")
    monkeypatch.setenv("CHAMPION_SECRET_TOKEN", "s3cret")
    (work / "env.py").write_text("import os\nprint(sorted(k for k in os.environ if k in "
                                 "('LD_LIBRARY_PATH', 'CHAMPION_SECRET_TOKEN', 'TMPDIR')))\n")
    out = run_script(ctx, "env.py", spec)
    assert "['LD_LIBRARY_PATH', 'TMPDIR']" in out and "s3cret" not in out


def test_tool_policy_and_config_validation(tmp_path):
    rule = rule_for("run_python_script")
    assert rule.right == "edit" and rule.approval == "always"
    for bad in ({"python": "python3"}, {"env": ["PATH"]}, {"env": ["MY_TOKEN"]}, {"runs_folder": "../x"},
                {"review": "yes"}):
        section = {"python": None, "env": ["LD_LIBRARY_PATH"], "runs_folder": "champion_runs", "review": False, **bad}
        with pytest.raises(ConfigError):
            make(tmp_path / str(abs(hash(str(bad)))), section)


# ------------------------------------------------------------------ M3c: undo of a run

def test_a_run_is_one_change_and_undo_removes_its_folder(setup):
    from champion.tools.changes import changes_text, undo
    ctx, work, asked, spec = setup
    (work / "make_csv.py").write_text(GOOD)
    out = run_script(ctx, "make_csv.py", spec)
    [run] = runs(work)
    assert "Change #1: the run folder; /undo removes it while its files are unchanged" in out
    assert str(run) in changes_text(ctx)
    report = undo(ctx)
    assert f"run folder {run} removed" in report and not run.exists() and (work / "make_csv.py").exists()


@pytest.mark.parametrize("change", ["edit", "add", "remove"])
def test_undo_refuses_a_run_folder_changed_after_the_run(setup, change):
    from champion.tools.changes import undo
    ctx, work, asked, spec = setup
    (work / "make_csv.py").write_text(GOOD)
    run_script(ctx, "make_csv.py", spec)
    [run] = runs(work)
    if change == "edit":
        (run / "out.csv").write_text("my own edit\n")
    elif change == "add":
        (run / "notes.md").write_text("mine\n")
    else:
        (run / "sub" / "note.txt").unlink()
    report = undo(ctx)
    assert "NOT undone" in report and "changed after the run" in report and run.exists()



# ------------------------------------------------------------------ M3e.5: hooks for server-backed runs

PRELUDE = "import builtins, os\nbuiltins.CHAMPION_FROM_PRELUDE = os.environ['CHAMPION_X']\n"


def test_prepare_prelude_note_and_finish_reach_the_run(setup):
    from champion.execution.scripts import Prepared
    ctx, work, asked, spec = setup
    calls = []
    spec = ScriptRun(spec.tool, spec.backend, note=lambda c: "server ready at 1.2.3.4:5",
                     prepare=lambda c: calls.append("prepare") or Prepared({"CHAMPION_X": "hello"}, ("on server S",),
                                                                           lambda: calls.append("finish")),
                     prelude=PRELUDE, prelude_label="connect to S")
    (work / "p.py").write_text("print('got', CHAMPION_FROM_PRELUDE)\n")
    out = run_script(ctx, "p.py", spec)
    assert "got hello" in out and "Run: PASSED" in out and calls == ["prepare", "finish"]
    assert out.splitlines()[1] == "on server S"
    assert "server ready at 1.2.3.4:5" in asked[0].note and "<Champion guard, connect to S, then the script>" in asked[0].argv


def test_finish_runs_after_a_failed_run_and_prepare_is_not_called_when_declined(setup):
    from champion.execution.scripts import Prepared
    ctx, work, asked, spec = setup
    calls = []
    spec = ScriptRun(spec.tool, spec.backend, prepare=lambda c: calls.append("prepare") or Prepared(
        finish=lambda: calls.append("finish")))
    (work / "bad.py").write_text("raise SystemExit(3)\n")
    assert "Run: FAILED" in run_script(ctx, "bad.py", spec) and calls == ["prepare", "finish"]
    calls.clear()
    ctx.approver = lambda request: False
    with pytest.raises(Exception, match="(?i)not approve|declin"):
        run_script(ctx, "bad.py", spec)
    assert calls == []


def test_a_failing_prepare_leaves_no_run_folder_and_a_refusing_note_asks_nothing(setup):
    from champion.tools.guard import ToolError
    ctx, work, asked, spec = setup
    (work / "s.py").write_text("print(1)\n")

    def broken(c):
        raise ToolError("the DPF server did not start")
    with pytest.raises(ToolError, match="did not start"):
        run_script(ctx, "s.py", ScriptRun(spec.tool, spec.backend, prepare=broken))
    assert runs(work) == []
    asked.clear()
    with pytest.raises(ToolError, match="not configured"):
        run_script(ctx, "s.py", ScriptRun(spec.tool, spec.backend, note=lambda c: (_ for _ in ()).throw(
            ToolError("server not configured"))))
    assert asked == []


def test_the_prelude_runs_under_the_guard_and_limits_come_from_the_spec(setup):
    import dataclasses

    from champion.execution.commands import Limits
    ctx, work, asked, spec = setup
    (work / "s.py").write_text("import time\ntime.sleep(5)\n")
    outside = work.parent / "prelude_was_here"
    out = run_script(ctx, "s.py", ScriptRun(spec.tool, spec.backend, prelude=f"open({str(outside)!r}, 'w')\n"))
    assert "Champion guard" in out and not outside.exists()
    quick = ScriptRun(spec.tool, spec.backend,
                      limits=lambda c: dataclasses.replace(Limits.from_config(c.config), timeout_seconds=1.0))
    out = run_script(ctx, "s.py", quick)
    assert "time limit" in out and "Run: FAILED" in out



def test_the_runs_home_and_tmpdir_scratch_is_removed_and_not_listed(setup):
    ctx, work, asked, spec = setup
    (work / "cache.py").write_text("import os\nfrom pathlib import Path\n"
                                   "Path(os.environ['TMPDIR'], 'scratch.txt').write_text('s')\n"
                                   "Path(os.environ['HOME'], '.cache').mkdir()\n"
                                   "Path(os.environ['HOME'], '.cache', 'fontlist.json').write_text('{}')\n"
                                   "Path('result.txt').write_text('r')\n")
    out = run_script(ctx, "cache.py", spec)
    [run] = runs(work)
    assert "Files written in the run folder: result.txt" in out and "fontlist" not in out and "scratch" not in out
    assert not (run / "tmp").exists() and (run / "result.txt").read_text() == "r"
