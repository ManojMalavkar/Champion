"""CR-23.4 (T1.5a, 9 Dec 2026): inputs bound to a script run (name=path), checked by trusted code before any
prompt, checked again just before the run, given to the script as CHAMPION_INPUTS."""

import json
import os

import pytest

from champion.core.config import ConfigError
from champion.execution.scripts import ScriptRun, host_python, make_script_tool, parse_inputs, run_script
from champion.policy.scope import PolicyDenied
from test_m3_scripts import context, make, runs, yes

COUNT = ('import json, os\n'
         'inputs = json.loads(os.environ["CHAMPION_INPUTS"])\n'
         'text = open(inputs["model"]).read()\n'
         'print("NODES", sum(1 for line in text.splitlines() if line[:1].isdigit()))\n')


@pytest.fixture
def env(tmp_path):
    config, work = make(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.k").write_text("*NODE\n1,0,0,0\n2,1,0,0\n*END\n")
    (data / "b.k").write_text("*NODE\n1,0,0,0\n2,1,0,0\n3,2,0,0\n*END\n")
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "s.k").write_text("*NODE\n1,0,0,0\n")
    asked = []
    ctx = context(config, approver=yes(asked))
    ctx.level = ctx.level.with_folder(data.resolve(), "read")
    (work / "count.py").write_text(COUNT)
    return ctx, work, data.resolve(), tmp_path, asked


def spec(ctx):
    return ScriptRun("run_model_script", host_python(ctx))


def test_the_same_script_runs_on_two_authorized_models(env):
    ctx, work, data, _, asked = env
    out_a = run_script(ctx, "count.py", spec(ctx), {}, inputs={"model": str(data / "a.k")})
    out_b = run_script(ctx, "count.py", spec(ctx), {}, inputs={"model": str(data / "b.k")})
    assert "NODES 2" in out_a and "NODES 3" in out_b
    assert str(data / "a.k") in asked[0].paths and "inputs (read-only): model=" in asked[0].note
    record = json.loads((sorted(runs(work))[-1] / "run.json").read_text())
    assert record["inputs"]["model"]["path"] == str(data / "b.k")


@pytest.mark.parametrize("how", ["outside", "traversal", "link", "missing"])
def test_unsafe_inputs_are_refused_before_any_prompt(env, how):
    ctx, work, data, tmp, asked = env
    if how == "outside":
        path = str(tmp / "secret" / "s.k")
    elif how == "traversal":
        path = str(data / ".." / "secret" / "s.k")
    elif how == "link":
        os.symlink(tmp / "secret" / "s.k", data / "l.k")
        path = str(data / "l.k")
    else:
        path = str(data / "none.k")
    audit = {}
    out = run_script(ctx, "count.py", spec(ctx), audit, inputs={"model": path})
    assert out.startswith("Not run: an input of count.py is not allowed") and asked == [] and runs(work) == []


def test_a_file_swapped_after_the_check_is_not_run(env):
    ctx, work, data, _, asked = env

    def swap(request):
        asked.append(request)
        (data / "a.k").write_text("*NODE\n9,0,0,0\n" * 5)
        return True

    ctx.approver = swap
    with pytest.raises(Exception, match="changed after the check"):
        run_script(ctx, "count.py", spec(ctx), {}, inputs={"model": str(data / "a.k")})


@pytest.mark.parametrize("value", ["model", "=x", "bad name=/x", "1x=/x"])
def test_bad_input_entries(value):
    with pytest.raises(PolicyDenied):
        parse_inputs([value])
    with pytest.raises(PolicyDenied, match="twice"):
        parse_inputs(["m=/a", "m=/b"])


def test_config_cannot_pass_champion_inputs(tmp_path):
    with pytest.raises(ConfigError, match="CHAMPION_INPUTS cannot be passed"):
        make(tmp_path, {"env": ["CHAMPION_INPUTS"]})


def test_only_a_tool_with_inputs_has_the_parameter():
    with_ = make_script_tool("run_t_in", lambda c: None, "Test.", with_inputs=True)
    without = make_script_tool("run_t_out", lambda c: None, "Test.")
    assert "inputs" in with_.params_json_schema["properties"]
    assert set(without.params_json_schema["properties"]) == {"path"}


def test_no_inputs_no_variable(env):
    ctx, work, _, _, _ = env
    (work / "show.py").write_text('import os\nprint("HAS", "CHAMPION_INPUTS" in os.environ)\n')
    assert "HAS False" in run_script(ctx, "show.py", spec(ctx), {})
