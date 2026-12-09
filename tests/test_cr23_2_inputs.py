"""CR-23.2 (T1.5a, 9 Dec 2026): safe input paths (resolve_input) and the literal-path check for every script tool
(was T1.4j for DPF only)."""

import os

import pytest

from champion.execution.scripts import ScriptRun, host_python, literal_paths, run_script
from champion.policy.access import make
from champion.policy.scope import PolicyDenied, resolve_input
from test_m3_scripts import context, make as make_config, runs, yes


@pytest.fixture
def tree(tmp_path):
    work, data, secret = tmp_path / "work", tmp_path / "data", tmp_path / "secret"
    for d in (work, data, secret):
        d.mkdir()
    (data / "model.k").write_text("*KEYWORD\n*END\n")
    (secret / "other.k").write_text("*KEYWORD\n")
    level = make("edit", "none").with_folder(data.resolve(), "read")
    return level, work.resolve(), data.resolve(), secret.resolve()


def test_an_authorized_file_resolves(tree):
    level, work, data, _ = tree
    assert resolve_input(level, work, str(data / "model.k")) == data / "model.k"


@pytest.mark.parametrize("how", ["outside", "traversal", "link_file", "link_folder", "missing", "folder", "fifo"])
def test_unsafe_inputs_are_refused(tree, how):
    level, work, data, secret = tree
    if how == "outside":
        text = str(secret / "other.k")
    elif how == "traversal":
        text = str(data / ".." / "secret" / "other.k")
    elif how == "link_file":
        os.symlink(secret / "other.k", data / "link.k")
        text = str(data / "link.k")
    elif how == "link_folder":
        os.symlink(secret, data / "linkdir")
        text = str(data / "linkdir" / "other.k")
    elif how == "missing":
        text = str(data / "nope.k")
    elif how == "folder":
        text = str(data)
    else:
        os.mkfifo(data / "pipe.k")
        text = str(data / "pipe.k")
    with pytest.raises(PolicyDenied):
        resolve_input(level, work, text)


def test_size_limit_and_folders_when_allowed(tree):
    level, work, data, _ = tree
    with pytest.raises(PolicyDenied, match="more than the limit"):
        resolve_input(level, work, str(data / "model.k"), max_bytes=3)
    assert resolve_input(level, work, str(data), folders=True) == data


def test_an_ended_grant_refuses_the_input(tree):
    from datetime import datetime, timedelta
    _, work, data, _ = tree
    ended = make("edit", "none").with_folder(data, "read", datetime.now().astimezone() - timedelta(minutes=1))
    with pytest.raises(PolicyDenied):
        resolve_input(ended, work, str(data / "model.k"))


def test_literal_paths_are_found():
    code = 'a = "/data/x.k"\nb = f"/runs/{n}/y"\nc = "rel.k"\nprint("/dev/null")\n'
    assert literal_paths(code) == ["/data/x.k", "/dev/null", "/runs/"]


def test_any_script_tool_refuses_a_literal_path_without_read_right_before_the_prompt(tmp_path):
    config, work = make_config(tmp_path)
    asked = []
    ctx = context(config, approver=yes(asked))
    (work / "peek.py").write_text('print(open("/etc/shadow_like_secret.k").read())\n')
    out = run_script(ctx, "peek.py", ScriptRun("run_python_script", host_python(ctx)))
    assert "your access does not allow reading" in out and asked == [] and runs(work) == []


def test_device_paths_are_not_refused(tmp_path):
    config, work = make_config(tmp_path)
    asked = []
    ctx = context(config, approver=yes(asked))
    (work / "dev.py").write_text('open("/dev/null", "w").write("x")\nprint("ok")\n')
    out = run_script(ctx, "dev.py", ScriptRun("run_python_script", host_python(ctx)))
    assert "ok" in out and len(asked) == 1
