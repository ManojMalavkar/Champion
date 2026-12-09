"""CR-23.6 (T1.5a, 9 Dec 2026): after-run hook (fail closed) and the run limit per user task (all script tools,
all specialists, changed scripts: 1 run + 2 repairs by default)."""

import inspect
import json

import pytest

from champion.core.config import ConfigError
from champion.core.runtime import ChampionRuntime
from champion.execution.scripts import ScriptRun, host_python, run_script
from test_m3_scripts import context, make, runs, yes


@pytest.fixture
def env(tmp_path):
    config, work = make(tmp_path)
    asked = []
    ctx = context(config, approver=yes(asked))
    for i in range(5):
        (work / f"s{i}.py").write_text(f'print("run {i}")\n')
    (work / "bad.py").write_text('import subprocess\n')
    return ctx, work, asked


def test_three_runs_then_refused_before_the_prompt(env):
    ctx, work, asked = env
    for i, tool in enumerate(("run_model_script", "run_pydyna_script", "run_python_script")):
        out = run_script(ctx, f"s{i}.py", ScriptRun(tool, host_python(ctx)), {})
        assert f"run {i}" in out and f"Script runs in this task: {i + 1} of 3" in out
    audit = {}
    out = run_script(ctx, "s3.py", ScriptRun("run_model_script", host_python(ctx)), audit)
    assert out.startswith("Not run: this task has already run 3 script(s)") and "Stop repairing" in out
    assert len(asked) == 3 and len(runs(work)) == 3 and audit["run_limit"] == {"runs": 3, "limit": 3}


def test_refused_runs_do_not_count(env):
    ctx, work, asked = env
    out = run_script(ctx, "bad.py", ScriptRun("run_model_script", host_python(ctx)), {})
    assert out.startswith("Not run: the static check") and ctx.task_runs == []


def test_a_new_user_task_starts_again():
    from champion.core import requests  # CR-24.2: a new request (not a confirmation) resets the count
    assert "begin_turn(self.context, text)" in inspect.getsource(ChampionRuntime.ask)
    assert "context.task_runs = []" in inspect.getsource(requests.begin_turn)


def test_the_limit_is_configurable_and_checked(tmp_path):
    config, work = make(tmp_path, {"max_runs_per_task": 1})
    ctx = context(config, approver=yes([]))
    (work / "a.py").write_text('print(1)\n')
    run_script(ctx, "a.py", ScriptRun("run_model_script", host_python(ctx)), {})
    assert "already run 1 script" in run_script(ctx, "a.py", ScriptRun("run_model_script", host_python(ctx)), {})
    for bad in (0, 11, "3", True):
        with pytest.raises(ConfigError, match="max_runs_per_task"):
            make(tmp_path / f"c{bad}", {"max_runs_per_task": bad})


@pytest.mark.parametrize("hook, passed, text", [
    (lambda c, r, rec: (True, ["contract: ok"]), True, "contract: ok"),
    (lambda c, r, rec: (False, ["contract: result.json missing"]), False, "contract: result.json missing"),
    (lambda c, r, rec: 1 / 0, False, "the after-run check failed: ZeroDivisionError"),
])
def test_after_run_decides_pass_or_fail(env, hook, passed, text):
    ctx, work, _ = env
    out = run_script(ctx, "s0.py", ScriptRun("run_model_script", host_python(ctx), after_run=hook), {})
    record = json.loads((runs(work)[-1] / "run.json").read_text())
    assert text in out and record["passed"] is passed and record["after_run"]["ok"] is passed
    assert ("Run: PASSED" if passed else "Run: FAILED") in out
