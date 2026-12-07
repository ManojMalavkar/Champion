"""T1.4a/T1.4b: run_dpf_script with a fake DPF server (listens on a free port) and a fake Python.

The fake server prints what the user's Ans.Dpf.Grpc.sh printed on Linux (1 Dec 2026): library paths,
the licensing message, then "server started on ip <ip> and port <port> with pid <pid>".
T1.4b (user, 1 Dec 2026): the server stays after the chat and is stopped only after an idle time.
"""

import asyncio
import json
import os
import signal
import stat
import time

import pytest
from fake_model import FakeModel, text, tool_call
from sandbox_mode import SANDBOX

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
SERVER = """#!/usr/bin/env python3
import os, socket, time
mark = os.environ["MARK_DIR"]
open(os.path.join(mark, "starts"), "a").write("started\\n")
open(os.path.join(mark, "server_env"), "w").write(os.environ.get("ANSYS_DPF_ACCEPT_LA", ""))
s = socket.socket()
s.bind(("127.0.0.1", 0))
s.listen(5)
print("/opt/dpf/aisol/lib/linx64:/opt/dpf/tp/hdf5/linx64/lib:", flush=True)
print("Messages file /opt/dpf/licensingclient/language/en-us/ansysli_msgs.xml does not exist.", flush=True)
print(f"server started on ip 127.0.0.1 and port {s.getsockname()[1]} with pid {os.getpid()}", flush=True)
s.settimeout(1)
end = time.time() + 300
while time.time() < end:  # accept and close, as a real server answers (port_open probes)
    try:
        s.accept()[0].close()
    except OSError:
        pass
"""
PYTHON = """#!/bin/sh
# M3e.5: called as python -c <guard> <run folder> <script> <network> <prelude>, in the run folder; the server
# address comes in CHAMPION_DPF_IP/PORT. Called with -c only (the sandbox asks for its folders): nothing.
[ -n "$3" ] || exit 0
printf '%s\\n' "$CHAMPION_DPF_IP" "$CHAMPION_DPF_PORT" "$4" "$DPF_DEFAULT_GRPC_MODE" "$LD_LIBRARY_PATH" "$5" > ran.txt
echo "time,kinetic,internal,total" > energies.csv
echo "wrote energies.csv"
"""


def ran(work):
    """M3e.5: ran.txt of the latest run folder (a path that does not exist when nothing ran)."""
    found = sorted(work.glob("champion_runs/*/ran.txt"))
    return found[-1] if found else work / "champion_runs" / "(none)" / "ran.txt"


def executable(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def setup(tmp_path):
    work = (tmp_path / "work").resolve()
    work.mkdir()
    state = tmp_path / "state"
    server = executable(tmp_path / "Ans.Dpf.Grpc.sh", SERVER)
    python = executable(tmp_path / "python", PYTHON)
    (work / "energies.py").write_text(SCRIPT)

    def make(mode="insecure", command=None, timeout=10, idle=120, run_timeout=600, adopt=True, direct=False,
             dpf_python=None, folders=()):
        access = ("access:\n  folders:\n" + "".join(f"    - {{path: '{f}', right: read}}\n" for f in folders)
                  if folders else "")  # T1.4j: folders the access level grants
        (tmp_path / "c.yaml").write_text(
            f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n"
            f"  scripts:\n    review: false\n    sandbox: {SANDBOX}\n"  # M3e.5: DPF runs are M3 runs
            f"pydyna:\n  dpf_server_command: '{server if command is None else command}'\n"
            f"  dpf_server_env: ['ANSYS_DPF_ACCEPT_LA=Y', 'MARK_DIR={tmp_path}']\n"
            f"  dpf_grpc_mode: {mode}\n  dpf_python: '{dpf_python or python}'\n  dpf_start_timeout_seconds: {timeout}\n"
            f"  dpf_server_idle_minutes: {idle}\n  dpf_run_timeout_seconds: {run_timeout}\n"
            f"  dpf_server_state_dir: '{state}'\n  dpf_server_adopt: {'true' if adopt else 'false'}\n"
            # T1.4i: these tests drive run_dpf_script through the model path; direct=True: Champion runs it
            f"orchestration:\n  direct_answers: {'true' if direct else 'false'}\n" + access)
        return load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path)
    yield make, work, tmp_path
    dpf_run.stop_server(state)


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


def recorded(tmp):
    return dpf_run.read_state(tmp / "state")


def wait_until(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return check()


def test_the_script_runs_on_the_server_champion_started_with_ip_and_port_from_its_output(setup, monkeypatch):
    make, work, tmp = setup
    # Linux: a shared-library Python. Keep the real value (the fake server runs with the venv's python3,
    # which needs it on Linux: libpython3.11.so); the test path goes in front.
    libraries = ":".join(p for p in ("/opt/ansa/python/linux64/lib64", os.environ.get("LD_LIBRARY_PATH", "")) if p)
    monkeypatch.setenv("LD_LIBRARY_PATH", libraries)
    monkeypatch.setenv("LD_PRELOAD", "/tmp/evil.so")
    rt, dpf, asked = run(make())
    state = recorded(tmp)
    address = f"127.0.0.1:{state['port']}"
    out = outputs(dpf, "run_dpf_script")[0]
    assert f"on the DPF server {address} (started by Champion now; kept running; stops after 120 min" in out
    assert "exit code 0" in out and "wrote energies.csv" in out and "Run: PASSED" in out
    assert "Files written in the run folder: energies.csv, ran.txt" in out  # M3e.5: in the run folder
    assert "energies.csv: 1 lines; first 1:\ntime,kinetic,internal,total" in out  # T1.4e: the file as it is
    ip, port, script, mode, libs, network = ran(work).read_text().splitlines()
    assert (ip, int(port), script, mode) == ("127.0.0.1", state["port"], str(ran(work).parent / "energies.py"), "insecure")
    assert network == "1" and not (work / "energies.csv").exists()  # M3e.5: guard with network; run folder only
    assert libs == libraries  # T1.4d: dpf_run_env passes LD_LIBRARY_PATH (not LD_PRELOAD)
    assert (tmp / "server_env").read_text().strip() == "Y"  # dpf_server_env goes to the server
    assert "server started on ip 127.0.0.1" in (tmp / "state" / "server.log").read_text()
    assert len(asked) == 1 and asked[0].tool == "run_dpf_script" and asked[0].command_class == "check"
    assert "SHA-256" in asked[0].note and "started now with" in asked[0].note and "insecure" in asked[0].note
    assert "starting can take several minutes" in asked[0].note
    row = [r for r in rt.audit.recent(10) if r["tool"] == "run_dpf_script"][0]
    args = json.loads(row["arguments"]) if isinstance(row["arguments"], str) else row["arguments"]
    assert args["server"] == address and len(args["sha256"]) == 64 and args["exit_code"] == 0
    assert args["env"] == ["CHAMPION_DPF_IP", "CHAMPION_DPF_PORT", "DPF_DEFAULT_GRPC_MODE", "LD_LIBRARY_PATH",
                           "PYTHONUNBUFFERED", "TMPDIR"]  # names only, never values (not LD_PRELOAD)


def test_the_server_outlives_the_chat_and_the_next_chat_reuses_it(setup):
    make, work, tmp = setup
    run(make())
    first = recorded(tmp)
    dpf_run._stop_at_exit()  # what /exit does: nothing for a kept server
    assert dpf_run.usable(recorded(tmp))
    rt, dpf, asked = run(make())  # a new chat
    out = outputs(dpf, "run_dpf_script")[0]
    assert "already running, reused" in out and f"running at 127.0.0.1:{first['port']}" in asked[0].note
    assert (tmp / "starts").read_text().splitlines() == ["started"]
    assert recorded(tmp)["last_used"] > first["last_used"]


def test_the_watchdog_stops_the_server_after_the_idle_time(setup):
    make, work, tmp = setup
    run(make(idle=0.04, run_timeout=1))  # 2.4 s idle
    state = recorded(tmp)
    assert dpf_run.port_open("127.0.0.1", state["port"])
    assert wait_until(lambda: recorded(tmp) is None, 15)
    assert wait_until(lambda: not dpf_run.port_open("127.0.0.1", state["port"]), 5)
    run(make(idle=0.04, run_timeout=1))  # stopped: the next run starts a new one
    assert (tmp / "starts").read_text().splitlines() == ["started", "started"]


def test_runs_keep_the_server_alive(setup):
    make, work, tmp = setup
    config = make(idle=0.1, run_timeout=1)  # 6 s idle
    run(config)
    port = recorded(tmp)["port"]
    for _ in range(3):
        time.sleep(2.5)
        run(config)
    assert recorded(tmp)["port"] == port and dpf_run.port_open("127.0.0.1", port)
    assert (tmp / "starts").read_text().splitlines() == ["started"]


def test_a_server_in_use_is_never_stopped_by_the_watchdog(setup):
    make, work, tmp = setup
    run(make(idle=0.02, run_timeout=1))  # 1.2 s idle
    folder = tmp / "state"
    lease = dpf_run.touch(folder, busy_seconds=4)  # a run holds the lease
    time.sleep(3)
    assert dpf_run.usable(recorded(tmp)), "stopped during the run"
    dpf_run.touch(folder, end=lease)  # run over
    assert wait_until(lambda: recorded(tmp) is None, 10)


def test_idle_zero_stops_the_server_when_champion_exits(setup):
    make, work, tmp = setup
    run(make(idle=0))
    port = recorded(tmp)["port"]
    dpf_run._stop_at_exit()
    assert recorded(tmp) is None and wait_until(lambda: not dpf_run.port_open("127.0.0.1", port), 5)


def test_a_dead_server_or_another_command_starts_a_new_one(setup):
    make, work, tmp = setup
    run(make())
    state = recorded(tmp)
    os.killpg(state["pgid"], signal.SIGKILL)
    assert wait_until(lambda: not dpf_run.port_open("127.0.0.1", state["port"]), 5)
    rt, dpf, asked = run(make())
    assert "started now with" in asked[0].note and "started by Champion now" in outputs(dpf, "run_dpf_script")[0]
    other = executable(tmp / "other.sh", SERVER)
    run(make(command=str(other)))
    assert (tmp / "starts").read_text().splitlines() == ["started"] * 3 and recorded(tmp)["command"] == str(other)


HUNG = """#!/usr/bin/env python3
import os, socket, time
open(os.path.join(os.environ["MARK_DIR"], "starts"), "a").write("started\\n")
s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()  # nothing answers there
print(f"server started on ip 127.0.0.1 and port {port} with pid {os.getpid()}", flush=True)
time.sleep(300)
"""


def test_a_live_server_whose_port_does_not_answer_is_replaced(setup):
    make, work, tmp = setup
    hung = executable(tmp / "hung.sh", HUNG)
    config = make(command=str(hung))
    run(config)
    first = recorded(tmp)
    assert dpf_run._alive(first["pid"]) and not dpf_run.port_open("127.0.0.1", first["port"])
    rt, dpf, asked = run(config)
    assert "started now with" in asked[0].note
    assert (tmp / "starts").read_text().splitlines() == ["started", "started"] and recorded(tmp)["pid"] != first["pid"]


def test_a_stopped_child_not_yet_collected_is_not_alive():
    import subprocess
    child = subprocess.Popen(["sleep", "30"])
    os.kill(child.pid, signal.SIGKILL)
    time.sleep(0.5)  # a zombie now: not collected yet
    assert not dpf_run._alive(child.pid)
    child.wait()


QUIET = """#!/usr/bin/env python3
import os, socket, time
mark = os.environ["MARK_DIR"]
open(os.path.join(mark, "starts"), "a").write("started\\n")
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(5); s.settimeout(1)
open(os.path.join(mark, "quiet_port"), "w").write(str(s.getsockname()[1]))
print("Messages file .../ansysli_msgs.xml does not exist.", flush=True)  # no address line
end = time.time() + 300
while time.time() < end:
    try:
        s.accept()[0].close()
    except OSError:
        pass
"""


HELPER = """#!/usr/bin/env python3
import os, socket, time
s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(5); s.settimeout(1)
open(os.path.join(os.environ["MARK_DIR"], "helper_port"), "w").write(str(s.getsockname()[1]))
end = time.time() + 300
while time.time() < end:
    try:
        s.accept()[0].close()
    except OSError:
        pass
"""


def real_layout(folder):
    """As on Linux (2 Dec 2026): Ans.Dpf.Grpc.sh starts a helper that listens on localhost first (the
    licence client), then Ans.Dpf.Grpc.exe, which prints no address line here."""
    folder.mkdir(exist_ok=True)
    executable(folder / "licence_client", HELPER)
    executable(folder / "Ans.Dpf.Grpc.exe", QUIET)
    return executable(folder / "Ans.Dpf.Grpc.sh", '#!/bin/sh\nd=$(dirname "$0")\n"$d/licence_client" &\n'
                      'sleep 1.5\nexec "$d/Ans.Dpf.Grpc.exe"\n')


def test_the_port_is_found_from_the_listening_socket_without_the_address_line(setup):
    make, work, tmp = setup
    command = real_layout(tmp / "install")
    rt, dpf, asked = run(make(command=str(command)))
    state = recorded(tmp)
    assert state["port"] == int((tmp / "quiet_port").read_text()) and state["ip"] == "127.0.0.1"
    assert state["port"] != int((tmp / "helper_port").read_text())  # T1.4f: never the helper's port
    assert "Ans.Dpf.Grpc.exe" in open(f"/proc/{state['pid']}/cmdline").read()
    assert "Run: PASSED" in outputs(dpf, "run_dpf_script")[0]
    assert ran(work).read_text().splitlines()[1] == str(state["port"])  # CHAMPION_DPF_PORT


def test_a_record_of_a_helper_is_not_reused_and_a_clean_server_is_started(setup):
    """T1.4f: the Linux server.json of 2 Dec 2026 recorded a helper's localhost port (alive, answering)."""
    import json
    import subprocess

    make, work, tmp = setup
    config = make()
    helper = executable(tmp / "licence_client", HELPER)
    process = subprocess.Popen([str(helper)], env={**os.environ, "MARK_DIR": str(tmp)}, start_new_session=True)
    try:
        assert wait_until(lambda: (tmp / "helper_port").exists() and
                          dpf_run.port_open("127.0.0.1", int((tmp / "helper_port").read_text())), 10)
        port = int((tmp / "helper_port").read_text())
        command = (tmp / "Ans.Dpf.Grpc.sh").as_posix()
        state = {"ip": "127.0.0.1", "port": port, "pid": process.pid, "pgid": process.pid, "command": command,
                 "started": time.time(), "last_used": time.time(), "idle_seconds": 7200, "busy_until": 0}
        (tmp / "state").mkdir(exist_ok=True)
        (tmp / "state" / "server.json").write_text(json.dumps(state))
        assert not dpf_run.usable(state, command)
        rt, dpf, asked = run(config)
        assert "Run: PASSED" in outputs(dpf, "run_dpf_script")[0]
        assert recorded(tmp)["port"] != port and (tmp / "starts").exists()
        assert wait_until(lambda: process.poll() is not None, 10)  # the bad record's group was stopped
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)


def test_two_runs_at_once_keep_their_own_leases(tmp_path):
    folder = tmp_path
    (folder / "server.json").write_text('{"ip": "127.0.0.1", "port": 1, "pid": 1, "last_used": 0}')
    first = dpf_run.touch(folder, busy_seconds=600)
    second = dpf_run.touch(folder, busy_seconds=900)
    until = dpf_run.read_state(folder)["busy_until"]
    dpf_run.touch(folder, end=first)  # the first run ends; the second is still running
    state = dpf_run.read_state(folder)
    assert state["busy_until"] == until and list(state["leases"]) == [second]
    dpf_run.touch(folder, end=second)
    assert dpf_run.read_state(folder)["busy_until"] == 0 and dpf_run.read_state(folder)["leases"] == {}


def own_server(folder):
    """A server the user started: Ans.Dpf.Grpc.exe next to the configured script (same install)."""
    import subprocess
    exe = executable(folder / "Ans.Dpf.Grpc.exe", QUIET)
    process = subprocess.Popen([str(exe)], env={**os.environ, "MARK_DIR": str(folder)}, start_new_session=True,
                               stdout=subprocess.DEVNULL)
    assert wait_until(lambda: (folder / "quiet_port").exists() and
                      dpf_run.port_open("127.0.0.1", int((folder / "quiet_port").read_text())), 10)
    (folder / "starts").unlink()
    return process, int((folder / "quiet_port").read_text())


def test_the_users_own_server_of_the_same_install_is_used_and_never_stopped(setup):
    make, work, tmp = setup
    process, port = own_server(tmp)
    try:
        rt, dpf, asked = run(make())
        assert f"your own server at 127.0.0.1:{port} (pid {process.pid}; Champion never stops it)" in asked[0].note
        out = outputs(dpf, "run_dpf_script")[0]
        assert f"on the DPF server 127.0.0.1:{port} (already running, reused; your own server; Champion never " \
               "stops it" in out and "Run: PASSED" in out
        assert not (tmp / "starts").exists()  # Champion started nothing
        state = recorded(tmp)
        assert state["adopted"] is True and state["pid"] == process.pid
        rt, dpf, asked = run(make())  # the next chat: the record is reused
        assert "already running, reused" in outputs(dpf, "run_dpf_script")[0] and not (tmp / "starts").exists()
        assert "(your own server; Champion never stops it)" in asked[0].note
        assert "forgot the DPF server" in dpf_run.stop_server(tmp / "state")
        dpf_run._stop_at_exit()
        assert process.poll() is None and dpf_run.port_open("127.0.0.1", port)  # still running
    finally:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)


def test_no_adoption_when_switched_off_or_from_another_install(setup, tmp_path_factory):
    make, work, tmp = setup
    other = tmp_path_factory.mktemp("other_install")
    process, port = own_server(other)
    try:
        run(make())  # another install folder: not adopted
        assert recorded(tmp)["port"] != port and (tmp / "starts").exists()
        dpf_run.stop_server(tmp / "state")
    finally:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)
    process, port = own_server(tmp)
    try:
        run(make(adopt=False))
        assert recorded(tmp)["port"] != port and not recorded(tmp).get("adopted")
    finally:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)


def test_group_0_1_and_our_own_group_are_never_signalled():
    import subprocess
    import sys
    code = ("import os; from champion.specialists.pydyna import dpf_run; "
            "dpf_run._kill_group(0, os.getpid()); dpf_run._kill_group(1, 1); "
            "dpf_run._kill_group(os.getpgrp(), os.getpid()); print('alive')")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         start_new_session=True)  # own group: a missing guard ends only this child
    assert out.stdout.strip() == "alive", out.stderr


def test_an_ipv6_listener_on_all_addresses_is_found():
    import socket
    try:
        s = socket.socket(socket.AF_INET6)
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        s.bind(("::", 0))
        s.listen(1)
    except OSError:
        pytest.skip("no IPv6 here")
    try:
        found = dpf_run.sockets_of([os.getpid()])
        assert (os.getpid(), "127.0.0.1", s.getsockname()[1]) in found
    finally:
        s.close()


def test_status_and_stop_by_hand(setup, capsys):
    make, work, tmp = setup
    run(make())
    port = recorded(tmp)["port"]
    assert dpf_run.main(["status", "--state-dir", str(tmp / "state")]) == 0
    assert f"DPF server at 127.0.0.1:{port}" in capsys.readouterr().out
    assert dpf_run.main(["stop", "--state-dir", str(tmp / "state")]) == 0
    assert "stopped the DPF server" in capsys.readouterr().out
    assert dpf_run.main(["status", "--state-dir", str(tmp / "state")]) == 1


def test_mtls_mode_sets_no_insecure_variable(setup):
    make, work, _ = setup
    run(make(mode="mtls"))
    assert ran(work).read_text().splitlines()[3] == ""


@pytest.mark.parametrize("approve", [False, None])
def test_no_yes_means_nothing_runs_and_no_server_starts(setup, approve):
    make, work, tmp = setup
    rt, dpf, asked = run(make(), approve=approve)
    rows = [r for r in rt.audit.recent(10) if r["tool"] == "run_dpf_script"]
    assert [r["decision"] for r in rows] == ["block"]  # a no (or no approver) stops the run (step 4d)
    assert not ran(work).exists() and not (tmp / "starts").exists()


def test_a_script_that_fails_the_checks_is_not_run_and_not_offered_for_approval(setup):
    make, work, tmp = setup
    (work / "energies.py").write_text(SCRIPT.replace("global_kinetic_energy", "global_kinetik_energy"))
    rt, dpf, asked = run(make())
    out = outputs(dpf, "run_dpf_script")[0]
    assert out.startswith("ERROR: not run: the script does not pass the checks now") and "check_dpf_script" in out
    assert asked == [] and not (tmp / "starts").exists() and not ran(work).exists()


def test_a_script_changed_after_the_approval_is_not_run(setup):
    make, work, _ = setup

    def change(request):
        (work / "energies.py").write_text(SCRIPT + "\nprint('added after the yes')\n")
        return True
    rt, dpf, asked = run(make(), approve=change)
    assert "changed after the check and approval" in outputs(dpf, "run_dpf_script")[0]
    assert not ran(work).exists()


def test_server_problems_are_reported_with_its_output(setup):
    make, work, tmp = setup
    dead = executable(tmp / "dead.sh", "#!/bin/sh\necho 'licence checkout failed'\nexit 3\n")
    out = outputs(run(make(command=str(dead)))[1], "run_dpf_script")[0]
    assert "stopped before it printed its address" in out and "licence checkout failed" in out
    quiet = executable(tmp / "quiet.sh", "#!/bin/sh\nexec sleep 300\n")
    out = outputs(run(make(command=str(quiet), timeout=1))[1], "run_dpf_script")[0]
    assert "neither printed its address nor listened on a port in 1 s" in out and recorded(tmp) is None
    out = outputs(run(make(command=""))[1], "run_dpf_script")[0]
    assert "pydyna.dpf_server_command is not set" in out and not ran(work).exists()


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
    assert not ran(work).exists()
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
    compile(dpf_run.WATCHDOG, "watchdog", "exec")
    assert "dpf.connect_to_server(ip=sys.argv[1], port=int(sys.argv[2]), as_global=True)" in dpf_run.WRAPPER
    assert "runpy.run_path(script, run_name='__main__')" in dpf_run.WRAPPER
    assert dpf_run.SERVER_LINE.search("server started on ip 10.106.20.128 and port 42203 with pid 1365750").groups() \
        == ("10.106.20.128", "42203", "1365750")


def test_a_dpf_run_request_goes_to_pydyna_and_its_dpf_core_agent():
    """Linux 1 Dec 2026: "DPF run" was answered by Champion ("I can't run Python scripts")."""
    import re

    from champion.specialists.pydyna import CODE, KEYWORD

    for words in ("DPF run", "Run the DPF script energies.py", "run energies.py with dpf"):
        assert any(re.search(p, words) for p in PYDYNA.route_patterns), words
        assert any(re.search(p, words) for p in DPF_CORE.route_patterns), words
        assert not any(re.search(p, words) for p in (*CODE.route_patterns, *KEYWORD.route_patterns)), words
    for spec in (PYDYNA, DPF_CORE, DPF_POST):
        text = " ".join(spec.description.split())
        assert "does not run code yet" not in text and "or run scripts yet" not in text
        assert "approval" in text
    assert "It runs PyDPF scripts (DPF run) on the DPF server" in " ".join(PYDYNA.description.split())
    for spec in (DPF_CORE, DPF_POST):
        assert "running a checked script on the DPF server" in " ".join(spec.description.split())
    assert "run the PyDPF script energies.py" in PYDYNA.routing_hints


def test_dpfctl_runs_without_the_runpy_warning(tmp_path):
    import subprocess
    import sys

    out = subprocess.run([sys.executable, "-W", "error::RuntimeWarning", "-m", "champion.specialists.pydyna.dpfctl",
                          "status", "--state-dir", str(tmp_path)], capture_output=True, text=True, timeout=120)
    assert out.returncode == 1 and "no DPF server started by Champion is running" in out.stdout
    assert "RuntimeWarning" not in out.stderr


ROUTES = {  # T1.4e: words -> (PyDyna at the top, the one sub-agent that gets them word for word)
    "Run energies.py.": "pydyna_dpf_core", "run energies.py": "pydyna_dpf_core",
    "Please run the script energies.py": "pydyna_dpf_core", "execute ./energies.py": "pydyna_dpf_core",
    "Re-run my energies.py": "pydyna_dpf_core", "Run the PyDPF-Post script post.py": "pydyna_dpf_post",
    "Write a PyDyna script shell_part.py": "pydyna_code", "check my PyDyna script build_deck.py": "pydyna_code",
    "Write a PyDPF script energies.py that writes the energies to a CSV, then run it.": "pydyna_dpf_core",
    "Explain *MAT_024.": "pydyna_keyword",
}


@pytest.mark.parametrize("words", sorted(ROUTES))
def test_run_requests_go_word_for_word_to_the_dpf_agent(words):
    import re

    from champion.specialists.pydyna import CODE, KEYWORD

    assert any(re.search(p, words) for p in PYDYNA.route_patterns)
    members = [s.name for s in (KEYWORD, CODE, DPF_POST, DPF_CORE) if any(re.search(p, words) for p in s.route_patterns)]
    assert members == [ROUTES[words]]


def test_run_energies_py_reaches_dpf_core_with_the_users_words_and_runs(setup):
    make, work, tmp = setup
    words = "Run energies.py."
    dpf = FakeModel([tool_call("run_dpf_script", {"path": "energies.py"}, "r1"), text("done")])
    rt, asked = runtime(make(), dpf)  # Champion's and PyDyna's models have no answers: they must not be asked
    asyncio.run(rt.ask(words))
    first = [i for i in dpf.calls[0]["input"] if isinstance(i, dict) and i.get("role") == "user"]
    assert first[-1]["content"] == words
    assert "Run: PASSED" in outputs(dpf, "run_dpf_script")[0] and len(asked) == 1


def test_a_script_without_ansys_dpf_is_not_run(setup):
    make, work, tmp = setup
    (work / "plain.py").write_text("print('hello')\n")
    dpf = FakeModel([tool_call("run_dpf_script", {"path": "plain.py"}, "r1"), text("done")])
    rt, asked = runtime(make(), dpf)
    asyncio.run(rt.ask("Run plain.py."))
    out = outputs(dpf, "run_dpf_script")[0]
    assert "plain.py is not a PyDPF script (it does not import ansys.dpf)" in out
    assert asked == [] and not (tmp / "starts").exists()


def test_rules_forbid_invented_approvals_and_added_units():
    group = " ".join(PYDYNA.instructions.split())
    assert ("Only their run_dpf_script result can say that a run waits for approval, was approved or declined, "
            "passed or failed: the approval prompt appears only while that tool runs. Never say so otherwise") in group
    for spec in (DPF_CORE, DPF_POST):
        rules = " ".join(spec.instructions.split())
        assert "Never add units, time units, physical meaning or trends the output does not state" in rules
        assert "Never say a run waits for approval unless run_dpf_script said so" in rules


def test_the_preview_counts_lines_and_skips_other_files(tmp_path):
    (tmp_path / "a.csv").write_text("h\n" + "".join(f"{i}\n" for i in range(9)))
    (tmp_path / "b.bin").write_bytes(b"\0" * 10)
    assert dpf_run.preview(tmp_path / "a.csv") == "a.csv: 10 lines; first 5:\nh\n0\n1\n2\n3"
    assert dpf_run.preview(tmp_path / "b.bin") == ""


def test_config_values_are_checked():
    good = dict(dpf_run.DEFAULTS)
    assert dpf_run.config_problems(good) == []
    assert dpf_run.server_env(["A=1", "LIC=6007@a,6007@b"]) == {"A": "1", "LIC": "6007@a,6007@b"}
    bad = {**good, "dpf_grpc_mode": "tls", "dpf_server_env": ["no equals"], "dpf_run_timeout_seconds": 0,
           "dpf_max_memory_bytes": -1, "dpf_server_command": None, "dpf_server_state_dir": None}
    assert len(dpf_run.config_problems(bad)) == 6
    assert dpf_run.config_problems({**good, "dpf_run_env": ["LD_PRELOAD", "PATH"]}) == [
        "pydyna.dpf_run_env: LD_PRELOAD, PATH cannot be passed to the run (fixed by Champion)"]
    assert dpf_run.config_problems({**good, "dpf_run_env": ["bad name"]}) != []
    assert dpf_run.config_problems({**good, "dpf_server_idle_minutes": -1}) != []
    assert dpf_run.config_problems({**good, "dpf_server_idle_minutes": 0}) == []



# ------------------------------------------------------------------ T1.4i: plain run requests, no model

@pytest.mark.parametrize("words", ["Run energies.py.", "run energies.py", "Please run the script energies.py",
                                   "execute ./energies.py", "Run the PyDPF script energies.py."])
def test_a_plain_run_request_is_run_by_champion_with_no_model_call(setup, words):
    make, work, tmp = setup
    dpf = FakeModel([])  # no scripted output: a model call would fail
    rt, asked = runtime(make(direct=True), dpf)
    turn = asyncio.run(rt.ask(words))
    assert dpf.calls == [] and turn.usage.requests == 0 and len(asked) == 1
    assert "answered directly with run_dpf_script" in turn.text and "Run: PASSED" in turn.text


def test_a_declined_direct_run_is_shown_and_no_model_is_asked(setup):
    make, work, tmp = setup
    dpf = FakeModel([])
    rt, asked = runtime(make(direct=True), dpf, approve=False)
    turn = asyncio.run(rt.ask("Run energies.py."))
    assert dpf.calls == [] and len(asked) == 1 and "declined" in turn.text and "Run: PASSED" not in turn.text


def test_a_refused_direct_run_is_final_with_no_prompt_and_no_model(setup):
    make, work, tmp = setup
    (work / "plain.py").write_text("print('hello')\n")
    dpf = FakeModel([])
    rt, asked = runtime(make(direct=True), dpf)
    turn = asyncio.run(rt.ask("Run plain.py."))
    assert dpf.calls == [] and asked == [] and "plain.py is not a PyDPF script" in turn.text


def test_more_than_a_plain_run_request_goes_to_the_model(setup):
    make, work, tmp = setup
    dpf = FakeModel([text("I will run it and then plot it.")])
    rt, asked = runtime(make(direct=True), dpf)
    turn = asyncio.run(rt.ask("Run energies.py and plot the kinetic energy."))
    assert len(dpf.calls) == 1 and asked == [] and "answered directly" not in turn.text



# ------------------------------------------------------------------ M3e.5: DPF runs are M3 runs

def test_a_dpf_run_has_a_run_folder_the_guard_the_sandbox_line_and_undo(setup):
    from champion.tools.changes import undo
    make, work, tmp = setup
    rt, dpf, asked = run(make())
    out = outputs(dpf, "run_dpf_script")[0]
    note = asked[0].note
    assert "in a new run folder; it may write only there" in note and "PyDPF script on the DPF server" in note
    assert ("OS sandbox bwrap (network allowed" if SANDBOX == "bwrap" else "NO OS sandbox") in note
    assert "<Champion guard, connect to the DPF server, then the script>" in asked[0].argv
    [folder] = list((work / "champion_runs").iterdir())
    record = json.loads((folder / "run.json").read_text())
    assert record["tool"] == "run_dpf_script" and record["passed"] and "Change #1: the run folder" in out
    assert f"run folder {folder} removed" in undo(rt.context) and not folder.exists()


def test_a_refusing_reviewer_stops_a_dpf_run_before_any_server_starts(setup, monkeypatch):
    from champion.execution import scripts as m3
    from champion.execution.review import Verdict
    make, work, tmp = setup
    monkeypatch.setattr(m3, "default_reviewer", lambda context: lambda *a, **kw: Verdict("deny", True, ["reads ~/.ssh"]))
    rt, dpf, asked = run(make())
    out = outputs(dpf, "run_dpf_script")[0]
    assert "Not run: the script reviewer refused energies.py" in out and "reads ~/.ssh" in out
    assert asked == [] and not (tmp / "starts").exists() and not ran(work).exists()


def test_the_guard_stops_a_dpf_script_writing_outside_its_run_folder(setup, monkeypatch):
    import sys
    make, work, tmp = setup
    monkeypatch.setattr(dpf_run, "PRELUDE", "pass\n")  # no real DPF server here: only the guard is tested
    # a path built at run time (the T1.4j path check sees only plain strings): the working folder, 3 levels up
    (work / "energies.py").write_text("from pathlib import Path\nfrom ansys.dpf import core as dpf\n"
                                      "(Path(__file__).resolve().parents[2] / 'outside.txt').write_text('x')\n")
    rt, dpf, asked = run(make(dpf_python=sys.executable))
    out = outputs(dpf, "run_dpf_script")[0]
    assert "Champion guard" in out and "Run: FAILED" in out and not (work / "outside.txt").exists()


def test_the_prelude_connects_to_the_server_from_the_run_environment():
    compile(dpf_run.PRELUDE, "prelude", "exec")
    assert "dpf.connect_to_server(ip=os.environ['CHAMPION_DPF_IP'], port=int(os.environ['CHAMPION_DPF_PORT'])" in dpf_run.PRELUDE
    assert "as_global=True" in dpf_run.PRELUDE



# ------------------------------------------------------------------ T1.4j: input paths and reviewer facts

def binout_script(path):
    return SCRIPT.replace('BINOUT = Path("binout0000")', f'BINOUT = Path({str(path)!r})')


def test_an_input_path_outside_the_users_folders_is_refused_before_anything(setup):
    make, work, tmp = setup
    results = tmp / "results"
    results.mkdir()
    (work / "energies.py").write_text(binout_script(results / "run.binout0000"))
    rt, dpf, asked = run(make())
    out = outputs(dpf, "run_dpf_script")[0]
    assert f"names {results / 'run.binout0000'}, which the DPF server would read" in out and "/access add" in out
    assert asked == [] and not (tmp / "starts").exists() and not ran(work).exists()


def test_a_granted_input_path_runs_and_the_reviewer_is_told_what_champion_does(setup, monkeypatch):
    from champion.execution import scripts as m3
    from champion.execution.review import Verdict
    make, work, tmp = setup
    results = tmp / "results"
    results.mkdir()
    (work / "energies.py").write_text(binout_script(results / "run.binout0000"))
    told = []
    monkeypatch.setattr(m3, "default_reviewer", lambda context: lambda *a, notes="": told.append(notes) or
                        Verdict("allow", True, ["writes energies.csv"]))
    rt, dpf, asked = run(make(folders=[results]))
    assert "Run: PASSED" in outputs(dpf, "run_dpf_script")[0] and len(asked) == 1
    [notes] = told
    assert "Champion itself connects it to Champion's own DPF server" in notes and str(results / "run.binout0000") in notes


def test_input_paths_are_the_absolute_plain_strings():
    text = ('import x\nA = "/data/run.binout"\nB = "rel/x"\nC = f"/tmp/{1}"\nE = f"{A}/inside"\nD = "/"\n'
            '"""/doc\nstring"""\n')
    assert dpf_run.input_paths(text) == ["/data/run.binout", "/tmp/"]  # an f-string by its fixed leading part
    assert dpf_run.input_paths("def (") == []
