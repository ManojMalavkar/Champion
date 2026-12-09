"""CR-23.5 (T1.5a, 9 Dec 2026): the guard records Python-level file reads of a run; run.json "read_files" is
never marked complete and says what is not seen."""

import json

from champion.execution.scripts import ScriptRun, host_python, run_script
from test_m3_scripts import context, make, runs, yes


def setup(tmp_path, code):
    config, work = make(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.k").write_text("*NODE\n1,0,0,0\n")
    ctx = context(config, approver=yes([]))
    ctx.level = ctx.level.with_folder(data.resolve(), "read")
    (work / "s.py").write_text(code)
    return ctx, work, data.resolve()


def record(work):
    return json.loads((sorted(runs(work))[-1] / "run.json").read_text())


def test_a_read_input_is_logged_and_python_itself_is_not(tmp_path):
    code = ('import json, os, csv, decimal\n'
            'p = json.loads(os.environ["CHAMPION_INPUTS"])["model"]\n'
            'open(p).read()\nopen("out.txt", "w").write("x")\nprint("done")\n')
    ctx, work, data = setup(tmp_path, code)
    out = run_script(ctx, "s.py", ScriptRun("run_model_script", host_python(ctx)), {},
                     inputs={"model": str(data / "a.k")})
    reads = record(work)["read_files"]
    assert reads["paths"] == [str(data / "a.k")] and reads["complete"] is False and "not seen" in reads["scope"]
    assert "files read (Python-level log, partial): 1: a.k" in out
    assert ".champion_reads.json" not in out  # not listed as a written file


def test_no_log_when_the_script_ends_without_cleanup(tmp_path):
    ctx, work, _ = setup(tmp_path, 'import os\nprint("bye", flush=True)\nos._exit(0)\n')
    out = run_script(ctx, "s.py", ScriptRun("run_model_script", host_python(ctx)), {})
    reads = record(work)["read_files"]
    assert reads["paths"] is None and "no read log" in reads["note"] and "files read: not known" in out
