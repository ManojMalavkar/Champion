"""CR-23.3 (T1.5a, 9 Dec 2026): run policy. A run is automatic only when trusted code finds every condition;
otherwise the approval prompt stays exactly as before. Off by default; DPF always asks; no OS sandbox -> ask;
reviewer refusal / error -> not run (fail closed); every decision in the audit arguments and run.json."""

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest
from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.execution import run_policy, sandbox
from champion.execution.review import Verdict
from champion.execution.scripts import ScriptRun, host_python, make_script_tool, run_script
from champion.doctor import check_script_runs
from champion.core.config import ConfigError
from test_m3_scripts import context, make, runs, yes

ALLOW = Verdict("allow", True, ["ok"])
CODE = 'print("hello from the run")\n'


class Config(dict):
    def get(self, key, default=None):
        return super().get(key, default)


ON = {"execution.scripts.autonomous": True, "execution.scripts.autonomous_tools": ["run_pydyna_script"]}
BOX = SimpleNamespace(read=("/usr", "/work"), network=False)


def decide(config=ON, tool="run_pydyna_script", network=False, box=BOX, findings=(), review=ALLOW):
    return run_policy.decide(Config(config), tool=tool, network=network, sandbox=box, findings=list(findings),
                             review=review)


def test_all_conditions_give_auto():
    d = decide()
    assert d.auto and d.as_dict()["decision"] == "auto" and d.facts["sandbox_reads_confined"]


@pytest.mark.parametrize("change, why", [
    (dict(config={}), "autonomous runs are off"),
    (dict(config={**ON, "execution.scripts.autonomous": "yes"}), "autonomous runs are off"),  # only True counts
    (dict(tool="run_python_script"), "not in execution.scripts.autonomous_tools"),
    (dict(tool="run_dpf_script", config={**ON, "execution.scripts.autonomous_tools": ["run_dpf_script"]}),
     "DPF runs always ask"),
    (dict(network=True), "needs the network"),
    (dict(box=None), "no OS sandbox"),
    (dict(box=SimpleNamespace(read=("/",), network=False)), "does not confine reads"),
    (dict(box=SimpleNamespace(read=("/work",), network=True)), "does not confine reads and network"),
    (dict(findings=["warning: x"]), "finding"),
    (dict(review=None), "no reviewer verdict allow"),
    (dict(review=Verdict("deny", False, ["no"])), "reviewer: deny"),
])
def test_any_missing_condition_gives_ask(change, why):
    d = decide(**change)
    assert not d.auto and any(why in r for r in d.reasons)


def setup_run(tmp_path, monkeypatch, autonomous, fake_box, approver=True):
    section = {"autonomous": autonomous, "autonomous_tools": ["run_pydyna_script"]}
    if fake_box:
        section["sandbox"] = "bwrap"
    config, work = make(tmp_path, section)
    asked = []
    ctx = context(config, approver=yes(asked) if approver else None)
    if fake_box:  # the decision path only: real bwrap enforcement is tested by the M3e tests on Linux
        interpreter = host_python(ctx).interpreter

        class FakeBox:
            read, write, network, program = (str(work), "/usr"), (), False, interpreter

            def argv(self, inner, cwd):
                return inner

            def describe(self):
                return "OS sandbox (test double)"

            def as_dict(self):
                return {"test": True}

        monkeypatch.setattr(sandbox, "plan", lambda *a, **k: FakeBox())
    (work / "hello.py").write_text(CODE)
    spec = ScriptRun("run_pydyna_script", host_python(ctx), reviewer=lambda *a, **k: ALLOW)
    return ctx, work, asked, spec


def test_auto_runs_without_a_prompt_and_records_the_decision(tmp_path, monkeypatch):
    ctx, work, asked, spec = setup_run(tmp_path, monkeypatch, True, True, approver=False)
    audit = {}
    out = run_script(ctx, "hello.py", spec, audit)
    assert "hello from the run" in out and "authorization: automatic" in out and asked == []
    assert audit["authorization"]["decision"] == "auto"
    record = json.loads((runs(work)[-1] / "run.json").read_text())
    assert record["authorization"]["decision"] == "auto"


def test_off_by_default_the_prompt_is_unchanged(tmp_path, monkeypatch):
    ctx, work, asked, spec = setup_run(tmp_path, monkeypatch, False, True)
    audit = {}
    out = run_script(ctx, "hello.py", spec, audit)
    assert len(asked) == 1 and asked[0].command_class == "check" and "authorization: user approval" in out
    assert audit["authorization"]["decision"] == "ask"


def test_no_sandbox_never_auto_and_without_an_approver_nothing_runs(tmp_path):
    section = {"autonomous": True, "autonomous_tools": ["run_pydyna_script"], "sandbox": "none"}
    config, work = make(tmp_path, section)
    ctx = context(config, approver=None)
    (work / "hello.py").write_text(CODE)
    with pytest.raises(Exception, match="approv|refused|declined"):
        run_script(ctx, "hello.py", ScriptRun("run_pydyna_script", host_python(ctx), reviewer=lambda *a, **k: ALLOW), {})
    assert runs(work) == []


def test_no_sandbox_with_an_approver_asks(tmp_path, monkeypatch):
    section = {"autonomous": True, "autonomous_tools": ["run_pydyna_script"], "sandbox": "none"}
    config, work = make(tmp_path, section)
    asked = []
    ctx = context(config, approver=yes(asked))
    (work / "hello.py").write_text(CODE)
    audit = {}
    run_script(ctx, "hello.py", ScriptRun("run_pydyna_script", host_python(ctx), reviewer=lambda *a, **k: ALLOW), audit)
    assert len(asked) == 1 and "no OS sandbox for this run" in audit["authorization"]["reasons"]


def test_a_reviewer_refusal_stops_before_any_prompt_or_run(tmp_path, monkeypatch):
    ctx, work, asked, spec = setup_run(tmp_path, monkeypatch, True, True)
    spec = ScriptRun("run_pydyna_script", spec.backend, reviewer=lambda *a, **k: Verdict("deny", False, ["unsafe"]))
    out = run_script(ctx, "hello.py", spec, {})
    assert out.startswith("Not run: the script reviewer refused") and asked == [] and runs(work) == []


def test_the_decision_is_in_the_audit_row(tmp_path, monkeypatch):
    ctx, work, asked, spec = setup_run(tmp_path, monkeypatch, True, True, approver=False)
    tool = make_script_tool("run_pydyna_script", lambda c: spec.backend, "test", reviewer=lambda c: spec.reviewer)
    raw = json.dumps({"path": "hello.py"})
    out = asyncio.run(tool.on_invoke_tool(ToolContext(ctx, usage=Usage(), tool_name="run_pydyna_script",
                                                      tool_call_id="t1", tool_arguments=raw), raw))
    assert "hello from the run" in out
    row = [r for r in ctx.audit.recent(10) if r["tool"] == "run_pydyna_script"][0]
    args = json.loads(row["arguments"]) if isinstance(row["arguments"], str) else row["arguments"]
    assert args["authorization"]["decision"] == "auto" and args["authorization"]["facts"]["sandbox"] is True


def test_config_defaults_and_types(tmp_path):
    config, _ = make(tmp_path)
    assert config.get("execution.scripts.autonomous") is False
    assert "run_dpf_script" not in config.get("execution.scripts.autonomous_tools")
    with pytest.raises(ConfigError, match="autonomous must be true or false"):
        make(tmp_path / "b", {"autonomous": "yes"})
    with pytest.raises(ConfigError, match="autonomous_tools must be a list"):
        make(tmp_path / "c", {"autonomous_tools": "run_pydyna_script"})


def test_the_doctor_line(tmp_path):
    config, _ = make(tmp_path)
    assert "every run asks for approval" in check_script_runs(config)[0].detail
    on, _ = make(tmp_path / "d", {"autonomous": True, "sandbox": "none"})
    assert check_script_runs(on)[0].status == "WARN" and "not bwrap" in check_script_runs(on)[0].detail
