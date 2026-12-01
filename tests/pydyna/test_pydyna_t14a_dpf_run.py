"""T1.4a: run_dpf_script, with a fake DPF server script and a fake Python (no real server needed).

The fake server prints what the user's Ans.Dpf.Grpc.sh printed on Linux (1 Dec 2026): library paths,
the licensing message, then "server started on ip <ip> and port <port> with pid <pid>".
"""

import asyncio
import json
import os
import stat

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.policy.tool_policy import rule_for
from champion.specialists.pydyna import DPF_CORE, DPF_POST, PYDYNA
from champion.specialists.pydyna import dpf_run
from champion.specialists.pydyna import dpf_templates as dt
from champion.storage.audit import AuditLog

pytest.importorskip("ansys.dpf.core")  # check_dpf_script needs the installed API
ASK = "Run the PyDPF script energies.py."
SCRIPT = dt.get("binout_global_energies").code
SERVER = """#!/bin/sh
echo "/opt/dpf/aisol/lib/linx64:/opt/dpf/tp/hdf5/linx64/lib:"
echo "Messages file /opt/dpf/licensingclient/language/en-us/ansysli_msgs.xml does not exist."
echo started >> "$MARK_DIR/starts"
echo "$ANSYS_DPF_ACCEPT_LA" > "$MARK_DIR/server_env"
echo "server started on ip 127.0.0.1 and port 50123 with pid $$"
exec sleep 300
"""
PYTHON = """#!/bin/sh
printf '%s\\n' "$3" "$4" "$5" "$DPF_DEFAULT_GRPC_MODE" > ran.txt
echo "time,kinetic,internal,total" > energies.csv
echo "wrote energies.csv"
"""


def executable(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def setup(tmp_path):
    work = (tmp_path / "work").resolve()
    work.mkdir()
    server = executable(tmp_path / "Ans.Dpf.Grpc.sh", SERVER)
    python = executable(tmp_path / "python", PYTHON)
    (work / "energies.py").write_text(SCRIPT)

    def make(mode="insecure", command=None, timeout=10):
        (tmp_path / "c.yaml").write_text(
            f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n"
            f"pydyna:\n  dpf_server_command: '{server if command is None else command}'\n"
            f"  dpf_server_env: ['ANSYS_DPF_ACCEPT_LA=Y', 'MARK_DIR={tmp_path}']\n"
            f"  dpf_grpc_mode: {mode}\n  dpf_python: '{python}'\n  dpf_start_timeout_seconds: {timeout}\n")
        return load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path)
    yield make, work, tmp_path
    dpf_run.stop_all()


def runtime(config, dpf, level="1.2", approve=True):
    rt = ChampionRuntime(config, model=FakeModel([]), audit=AuditLog(), level=level,
                         agent_factory=lambda model: orch.build_orchestrator(
                             model, [PYDYNA], config, models=lambda spec, parent: {"pydyna": FakeModel([]),
                                                                                    "pydyna_dpf_core": dpf}.get(
                                 spec.name) or FakeModel([text("x")])))
    asked = []
    if approve is not None:
        rt.context.approver = lambda request: asked.append(request) or (approve(request) if callable(approve) else approve)
    return rt, asked


def outputs(model, tool):
    found = []
    for call in model.calls:
        names = {i.get("call_id"): i.get("name") for i in call["input"]
                 if isinstance(i, dict) and i.get("type") == "function_call"}
        found += [i["output"] for i in call["input"] if isinstance(i, dict)
                  and i.get("type") == "function_call_output" and names.get(i["call_id"]) == tool
                  and i["output"] not in found]
    return found


def run(config, calls=1, **kw):
    dpf = FakeModel([tool_call("run_dpf_script", {"path": "energies.py"}, f"r{n}") for n in range(calls)] + [text("done")])
    rt, asked = runtime(config, dpf, **kw)
    asyncio.run(rt.ask(ASK))
    return rt, dpf, asked


def test_the_script_runs_on_the_server_champion_started_with_ip_and_port_from_its_output(setup):
    make, work, tmp = setup
    rt, dpf, asked = run(make())
    out = outputs(dpf, "run_dpf_script")[0]
    assert "on the DPF server 127.0.0.1:50123 (started by Champion for this chat, gRPC mode insecure)" in out
    assert "exit code 0" in out and "wrote energies.csv" in out and out.endswith("Run: PASSED")
    assert "Files written or changed in the working folder: energies.csv, ran.txt" in out
    ip, port, script, mode = (work / "ran.txt").read_text().splitlines()
    assert (ip, port, script, mode) == ("127.0.0.1", "50123", str(work / "energies.py"), "insecure")
    assert (tmp / "server_env").read_text().strip() == "Y"  # dpf_server_env goes to the server
    assert len(asked) == 1 and asked[0].tool == "run_dpf_script" and asked[0].command_class == "check"
    assert "SHA-256" in asked[0].note and "started now with" in asked[0].note and "insecure" in asked[0].note
    row = [r for r in rt.audit.recent(10) if r["tool"] == "run_dpf_script"][0]
    args = json.loads(row["arguments"]) if isinstance(row["arguments"], str) else row["arguments"]
    assert args["server"] == "127.0.0.1:50123" and len(args["sha256"]) == 64 and args["exit_code"] == 0


def test_a_second_run_reuses_the_server_and_exit_stops_it(setup):
    make, work, tmp = setup
    rt, dpf, asked = run(make(), calls=2)
    first, second = outputs(dpf, "run_dpf_script")
    assert "started by Champion earlier in this chat" in second and len(asked) == 2
    assert "running at 127.0.0.1:50123" in asked[1].note
    assert (tmp / "starts").read_text().splitlines() == ["started"]
    server = dpf_run.session_server(rt.context)
    assert server is not None and server.alive
    dpf_run.stop_all()
    assert not server.alive and dpf_run.session_server(rt.context) is None


def test_mtls_mode_sets_no_insecure_variable(setup):
    make, work, _ = setup
    run(make(mode="mtls"))
    assert (work / "ran.txt").read_text().splitlines()[3] == ""


@pytest.mark.parametrize("approve", [False, None])
def test_no_yes_means_nothing_runs_and_no_server_starts(setup, approve):
    make, work, tmp = setup
    rt, dpf, asked = run(make(), approve=approve)
    rows = [r for r in rt.audit.recent(10) if r["tool"] == "run_dpf_script"]
    assert [r["decision"] for r in rows] == ["block"]  # a no (or no approver) stops the run (step 4d)
    assert not (work / "ran.txt").exists() and not (tmp / "starts").exists()


def test_a_script_that_fails_the_checks_is_not_run_and_not_offered_for_approval(setup):
    make, work, tmp = setup
    (work / "energies.py").write_text(SCRIPT.replace("global_kinetic_energy", "global_kinetik_energy"))
    rt, dpf, asked = run(make())
    out = outputs(dpf, "run_dpf_script")[0]
    assert out.startswith("ERROR: not run: the script does not pass the checks now") and "check_dpf_script" in out
    assert asked == [] and not (tmp / "starts").exists() and not (work / "ran.txt").exists()


def test_a_script_changed_after_the_approval_is_not_run(setup):
    make, work, _ = setup

    def change(request):
        (work / "energies.py").write_text(SCRIPT + "\nprint('added after the yes')\n")
        return True
    rt, dpf, asked = run(make(), approve=change)
    assert "changed after the approval" in outputs(dpf, "run_dpf_script")[0]
    assert not (work / "ran.txt").exists()


def test_server_problems_are_reported_with_its_output(setup):
    make, work, tmp = setup
    dead = executable(tmp / "dead.sh", "#!/bin/sh\necho 'licence checkout failed'\nexit 3\n")
    out = outputs(run(make(command=str(dead)))[1], "run_dpf_script")[0]
    assert "stopped before it printed its address" in out and "licence checkout failed" in out
    quiet = executable(tmp / "quiet.sh", "#!/bin/sh\nexec sleep 300\n")
    out = outputs(run(make(command=str(quiet), timeout=1))[1], "run_dpf_script")[0]
    assert "printed no address in 1 s" in out and dpf_run._RUNNING == []
    out = outputs(run(make(command=""))[1], "run_dpf_script")[0]
    assert "pydyna.dpf_server_command is not set" in out and not (work / "ran.txt").exists()


def test_only_scripts_in_the_working_folder_with_a_good_name_run(setup):
    make, work, tmp = setup
    (work / "pandas.py").write_text(SCRIPT)
    (tmp / "outside.py").write_text(SCRIPT)
    for path in ("pandas.py", str(tmp / "outside.py")):
        dpf = FakeModel([tool_call("run_dpf_script", {"path": path}, "r1"), text("done")])
        rt, asked = runtime(make(), dpf)
        asyncio.run(rt.ask(ASK))
        out = outputs(dpf, "run_dpf_script")[0]
        assert out.startswith(("ERROR:", "BLOCKED:")) and asked == []
    assert not (work / "ran.txt").exists()
    dpf = FakeModel([tool_call("run_dpf_script", {"path": str(tmp / "outside.py")}, "r1"), text("done")])
    rt, asked = runtime(make(), dpf, level="2.2")  # outside readable: still only the working folder runs
    asyncio.run(rt.ask(ASK))
    assert "is not in the working folder" in outputs(dpf, "run_dpf_script")[0] and asked == []


def test_not_offered_without_edit_access_and_the_rules_say_how_to_use_it(setup):
    make, _, _ = setup
    dpf = FakeModel([text("no run")])
    rt, _ = runtime(make(), dpf, level="1.1")
    asyncio.run(rt.ask(ASK))
    assert "run_dpf_script" not in dpf.calls[0]["tools"] and "check_dpf_script" in dpf.calls[0]["tools"]
    assert rule_for("run_dpf_script").approval == "always" and rule_for("run_dpf_script").right == "edit"
    for spec in (DPF_CORE, DPF_POST):
        rules = " ".join(spec.instructions.split())
        assert "run_dpf_script(path) runs a saved script" in rules and "Never ask the user for an ip or port" in rules


def test_the_wrapper_connects_globally_then_runs_the_unchanged_script():
    compile(dpf_run.WRAPPER, "wrapper", "exec")
    assert "dpf.connect_to_server(ip=sys.argv[1], port=int(sys.argv[2]), as_global=True)" in dpf_run.WRAPPER
    assert "runpy.run_path(script, run_name='__main__')" in dpf_run.WRAPPER
    assert dpf_run.SERVER_LINE.search("server started on ip 10.106.20.128 and port 42203 with pid 1365750").groups() \
        == ("10.106.20.128", "42203")


def test_config_values_are_checked():
    good = dict(dpf_run.DEFAULTS)
    assert dpf_run.config_problems(good) == []
    assert dpf_run.server_env(["A=1", "LIC=6007@a,6007@b"]) == {"A": "1", "LIC": "6007@a,6007@b"}
    bad = {**good, "dpf_grpc_mode": "tls", "dpf_server_env": ["no equals"], "dpf_run_timeout_seconds": 0,
           "dpf_max_memory_bytes": -1, "dpf_server_command": None}
    assert len(dpf_run.config_problems(bad)) == 5
