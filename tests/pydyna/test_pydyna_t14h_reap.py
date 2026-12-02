"""T1.4h: start scripts stopped by someone else (watchdog, dpfctl, the user) do not stay <defunct>."""

import os
import signal
import subprocess
import time

from champion.specialists.pydyna import dpf_run


def state(pid):
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return None  # gone: reaped


def started(seconds="30"):
    child = subprocess.Popen(["sleep", seconds], start_new_session=True)
    dpf_run._CHILDREN.append(child)
    return child


def test_a_start_script_killed_from_outside_is_reaped_by_the_reaper(monkeypatch):
    monkeypatch.setattr(dpf_run, "REAP_SECONDS", 0.1)
    monkeypatch.setattr(dpf_run, "_REAPER", [])
    child = started()
    dpf_run._start_reaper()
    os.killpg(child.pid, signal.SIGTERM)  # as the idle watchdog or dpfctl stop do, from another process
    deadline = time.monotonic() + 5
    while state(child.pid) is not None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert state(child.pid) is None and child not in dpf_run._CHILDREN


def test_reap_children_collects_exited_scripts_and_keeps_running_ones():
    done, running = started("0"), started("30")
    deadline = time.monotonic() + 5
    while state(done.pid) != "Z" and time.monotonic() < deadline:  # exited, not yet collected: a zombie
        time.sleep(0.05)
    assert state(done.pid) == "Z"
    assert dpf_run.reap_children() >= 1
    assert state(done.pid) is None and done not in dpf_run._CHILDREN and running in dpf_run._CHILDREN
    os.killpg(running.pid, signal.SIGKILL)
    running.wait()
    dpf_run._CHILDREN.remove(running)
