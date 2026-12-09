"""CR-23.9 (T1.5a-M0, 9 Dec 2026): a run with reads_only_inputs may read only its bound inputs (plus system files
and Champion's Python); other files are refused by the guard."""

import json

from champion.execution.scripts import ScriptRun, host_python, run_script
from test_m3_scripts import context, make, runs, yes

CODE = ('import json, os, csv, decimal, datetime\n'
        'files = json.loads(os.environ["CHAMPION_INPUTS"])\n'
        'print("VISIBLE", "CHAMPION_READ_ALLOW" in os.environ)\n'
        'print("A", len(open(files["model"]).read()))\n'
        'try:\n    open(os.environ_path).read()\nexcept AttributeError:\n    pass\n'
        'try:\n    open(%r).read()\n    print("OTHER READ")\nexcept PermissionError as exc:\n    print("REFUSED", exc)\n')


def setup(tmp_path, only):
    config, work = make(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.k").write_text("*KEYWORD\n*END\n")
    (data / "other.k").write_text("*KEYWORD\n")          # readable for the user, but not bound
    ctx = context(config, approver=yes([]))
    ctx.level = ctx.level.with_folder(data.resolve(), "read")
    (work / "s.py").write_text(CODE % str(data / "other.k"))
    spec = ScriptRun("run_model_script", host_python(ctx), reads_only_inputs=only)
    return run_script(ctx, "s.py", spec, {}, inputs={"model": str(data / "a.k")})


def test_only_bound_inputs_are_readable(tmp_path):
    out = setup(tmp_path, True)
    assert "A 14" in out and "REFUSED Champion guard: reading" in out and "OTHER READ" not in out
    assert "VISIBLE False" in out


def test_without_the_option_reads_are_as_before(tmp_path):
    out = setup(tmp_path, False)
    assert "OTHER READ" in out
