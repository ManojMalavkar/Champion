"""M3e: script runs in an OS sandbox (bubblewrap). Real-bwrap tests run where bwrap works (Linux)."""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml
from sandbox_mode import BWRAP, SANDBOX

from champion.core.config import ConfigError, load_config
from champion.core.context import ChampionContext
from champion.execution import sandbox
from champion.execution.scripts import ScriptRun, host_python, run_script
from champion.storage.audit import AuditLog

real = pytest.mark.skipif(SANDBOX != "bwrap", reason="bwrap cannot make a sandbox on this machine")


def config(tmp_path, **scripts):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    (tmp_path / "c.yaml").write_text(yaml.safe_dump({"llm": {"model_id": "m"}, "execution": {
        "working_directory": str(work), "scripts": {"review": False, **scripts}}}))
    return load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path), work


def box(tmp_path, monkeypatch, outside="none", network=False, folders=()):
    cfg, work = config(tmp_path, bwrap="/fake/bwrap")
    monkeypatch.setattr(sandbox, "probe", lambda program: "")
    monkeypatch.setattr(sandbox, "interpreter_folders", lambda python, library="": (sys.prefix,))
    run = work / "champion_runs" / "r1"  # not made yet: as in run_script, the sandbox is planned first
    ctx = SimpleNamespace(config=cfg, working_directory=work,
                          level=SimpleNamespace(outside=outside, folders=tuple(folders)))
    return sandbox.plan(ctx, sys.executable, str(run), {}, network=network), work, run


def pairs(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def test_the_sandbox_has_new_namespaces_no_network_and_only_the_run_folder_writable(tmp_path, monkeypatch):
    secret = tmp_path / "secret"
    secret.mkdir()
    granted = tmp_path / "inputs"
    granted.mkdir()
    sb, work, run = box(tmp_path, monkeypatch, folders=[SimpleNamespace(path=granted, right="read"),
                                                          SimpleNamespace(path=secret, right="none")])
    argv = sb.argv(["python", "-c", "x"], str(run))
    for flag in ("--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-net",
                 "--die-with-parent", "--new-session"):
        assert flag in argv
    read, write = pairs(argv, "--ro-bind"), pairs(argv, "--bind")
    assert "/" not in read and str(work) in read and str(granted) in read and "/usr" in read
    assert str(secret) not in read and write == sorted({str(run), os.path.realpath(run)})
    assert argv.index("--bind") > max(i for i, a in enumerate(argv) if a == "--ro-bind")  # on top of the ro ones
    assert argv[argv.index("--setenv") + 1:argv.index("--setenv") + 3] == ["HOME", os.path.realpath(run / "tmp")]
    assert argv[-3:] == ["python", "-c", "x"] and argv[argv.index("--chdir") + 1] == str(run)
    assert "no network" in sb.describe() and "writable: the run folder only" in sb.describe()


def test_reading_outside_binds_all_of_root_read_only_and_a_network_backend_keeps_it(tmp_path, monkeypatch):
    sb, work, run = box(tmp_path, monkeypatch, outside="read", network=True)
    argv = sb.argv(["python"], str(run))
    assert sb.read == ("/",) and argv[argv.index("--ro-bind") + 1] == "/" and "--unshare-net" not in argv


def test_minimal_keeps_real_paths_and_drops_nested_missing_and_relative(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "link").symlink_to(tmp_path / "a")
    found = sandbox.minimal([str(tmp_path / "a" / "b"), str(tmp_path / "a"), str(tmp_path / "link"),
                             str(tmp_path / "missing"), "relative/x", ""])
    assert found == tuple(sorted([str(tmp_path / "a"), str(tmp_path / "link")]))


def setup_run(tmp_path, **scripts):
    cfg, work = config(tmp_path, **scripts)
    asked, reviewed = [], []
    ctx = ChampionContext.from_config(cfg, level="1.2", audit=AuditLog())
    ctx.approver = lambda request: asked.append(request) or True
    (work / "s.py").write_text("from pathlib import Path\nPath('out.txt').write_text('done')\n")
    spec = ScriptRun("run_python_script", host_python(ctx), reviewer=lambda *a: reviewed.append(a))
    return ctx, work, asked, reviewed, spec


def test_bwrap_configured_but_not_usable_refuses_before_the_reviewer_and_the_prompt(tmp_path):
    ctx, work, asked, reviewed, spec = setup_run(tmp_path, sandbox="bwrap", bwrap="/nonexistent/bwrap")
    out = run_script(ctx, "s.py", spec)
    assert out.startswith("Not run: s.py would run in the OS sandbox") and "bwrap not found" in out
    assert "execution.scripts.sandbox: none" in out and asked == [] and reviewed == []
    assert not (work / "champion_runs").exists() or not any((work / "champion_runs").iterdir())


def test_without_a_sandbox_the_prompt_says_so(tmp_path):
    ctx, work, asked, reviewed, spec = setup_run(tmp_path, sandbox="none")
    spec = ScriptRun("run_python_script", host_python(ctx))
    assert "Run: PASSED" in run_script(ctx, "s.py", spec)
    assert "NO OS sandbox (execution.scripts.sandbox: none)" in asked[0].note


def test_a_run_goes_through_bwrap_with_the_planned_binds(tmp_path, monkeypatch):
    log = tmp_path / "bwrap_argv.json"
    fake = tmp_path / "bwrap"  # records its argv, then runs the command after --chdir <folder>
    fake.write_text(f"#!{sys.executable}\nimport json, os, sys\nargs = sys.argv[1:]\n"
                    f"open({str(log)!r}, 'w').write(json.dumps(args))\n"
                    "i = args.index('--chdir')\nos.chdir(args[i + 1])\nos.execv(args[i + 2], args[i + 2:])\n")
    fake.chmod(0o755)
    monkeypatch.setattr(sandbox, "probe", lambda program: "")
    ctx, work, asked, reviewed, spec = setup_run(tmp_path, sandbox="bwrap", bwrap=str(fake))
    spec = ScriptRun("run_python_script", host_python(ctx))
    out = run_script(ctx, "s.py", spec)
    assert "Run: PASSED" in out and "OS sandbox bwrap (no network" in asked[0].note
    argv = json.loads(log.read_text())
    [run] = [p for p in (work / "champion_runs").iterdir()]
    assert pairs(argv, "--bind") == sorted({str(run), os.path.realpath(run)}) and "--unshare-net" in argv
    record = json.loads((run / "run.json").read_text())
    assert record["sandbox"]["program"] == str(fake) and record["sandbox"]["write"] == pairs(argv, "--bind")


@pytest.mark.parametrize("scripts, message", [({"sandbox": "maybe"}, "execution.scripts.sandbox must be bwrap or none"),
                                              ({"bwrap": "bin/bwrap"}, "execution.scripts.bwrap must be an absolute")])
def test_config_values_are_checked(tmp_path, scripts, message):
    with pytest.raises(ConfigError, match=message):
        config(tmp_path, **scripts)


# ------------------------------------------------------------------ real bwrap (Linux acceptance)

def real_box(tmp_path, folders=()):
    cfg, work = config(tmp_path, bwrap=BWRAP)
    run = work / "champion_runs" / "r1"
    (run / "tmp").mkdir(parents=True)
    ctx = SimpleNamespace(config=cfg, working_directory=work, level=SimpleNamespace(outside="none", folders=folders))
    env = {n: os.environ[n] for n in ("LD_LIBRARY_PATH",) if n in os.environ}
    return sandbox.plan(ctx, sys.executable, str(run), env), work, run, env


def inside(sb, run, env, code):
    return subprocess.run(sb.argv([sys.executable, "-c", code], str(run)), capture_output=True, text=True,
                          timeout=60, env={"PATH": "/usr/bin:/bin", **env})


@real
def test_real_only_the_run_folder_can_be_written(tmp_path):
    sb, work, run, env = real_box(tmp_path)
    done = inside(sb, run, env, f"open({str(run / 'ok.txt')!r}, 'w').write('x')\nopen({str(work / 'no.txt')!r}, 'w')")
    assert (run / "ok.txt").read_text() == "x" and not (work / "no.txt").exists()
    assert "Read-only file system" in done.stderr


@real
def test_real_folders_not_granted_are_not_there_and_there_is_no_network(tmp_path):
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key").write_text("s")
    sb, work, run, env = real_box(tmp_path)
    done = inside(sb, run, env, "import os, socket\nprint('secret:', os.path.exists(%r))\n"
                                "socket.create_connection(('1.1.1.1', 53), 3)" % str(secret / "key"))
    assert "secret: False" in done.stdout and "unreachable" in done.stderr.lower()
