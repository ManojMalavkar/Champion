"""CR-21 (Linux 7 Dec 2026): a PyDPF run ended with "exit code 139" and no output - the script had printed
before it crashed (segmentation fault), but its buffered output was lost and the crash was not named."""

import json

import pytest

from champion.execution.scripts import ScriptRun, crash_note, host_python, run_script
from test_m3_scripts import context, make, runs, yes

CRASH = 'print("before the crash")\nimport faulthandler\nfaulthandler._sigsegv()\n'


@pytest.mark.parametrize("code, note", [
    (139, " (crashed: segmentation fault, signal 11)"),   # bwrap: 128 + signal
    (-11, " (crashed: segmentation fault, signal 11)"),   # no sandbox: minus the signal
    (134, " (crashed: aborted, signal 6)"),
    (137, " (crashed: killed (for example out of memory), signal 9)"),
    (0, ""), (1, ""), (2, ""), (128, ""), (200, ""), (None, ""),
])
def test_an_exit_code_that_means_a_signal_is_named(code, note):
    assert crash_note(code) == note


def test_a_crashing_script_keeps_its_output_and_the_crash_is_named(tmp_path):
    config, work = make(tmp_path)
    asked = []
    ctx = context(config, approver=yes(asked))
    (work / "crash.py").write_text(CRASH)
    out = run_script(ctx, "crash.py", ScriptRun("run_python_script", host_python(ctx)))
    assert "crashed: segmentation fault, signal 11" in out
    assert "before the crash" in out          # unbuffered: printed before the crash, still shown
    assert "Run: FAILED" in out
    record = json.loads((runs(work)[-1] / "run.json").read_text())
    assert record["crash"] == "crashed: segmentation fault, signal 11" and record["passed"] is False
