"""T1.4a: Champion runs a checked PyDPF script on a DPF server it starts itself (user, 1 Dec 2026).

The user's DPF Server 2026 R1 is started with a script (``Ans.Dpf.Grpc.sh``) that prints
"server started on ip <ip> and port <port> with pid <pid>"; the port changes at every start.
Champion's venv (ansys-dpf-core 0.16.3) connects only with ``DPF_DEFAULT_GRPC_MODE=insecure``
(its default is mTLS: "Configured for mTLS but ANSYS_GRPC_CERTIFICATES is not defined").

``run_dpf_script(path)``:

1. The script must be a .py file in the working folder (guard path rules) and pass
   ``check_dpf_script`` and ``code_check`` now, on its current text (nothing is trusted from an
   earlier check).
2. The user approves every run (path, SHA-256, server, gRPC mode, time limit). No approver
   (``champion chat -q``, tests): refused, nothing runs.
3. After the yes: Champion uses its running DPF server or starts one (``pydyna.dpf_server_command``
   with ``pydyna.dpf_server_env``, e.g. the licence variables); ip and port are read from the
   server's own output (T1.4b, user 1 Dec 2026: starting takes time, so keep it). The server runs
   detached (own session, output in ``server.log``): closing the terminal or ``/exit`` does not stop
   it; ``server.json`` (ip, port, pid, last use) in ``pydyna.dpf_server_state_dir`` (default
   ``~/.champion/dpf_server``) lets every later chat reuse it when its process is alive and its port
   answers. A watchdog started with it stops it after ``pydyna.dpf_server_idle_minutes`` without a
   run (0: stop when Champion exits). By hand: ``python -m champion.specialists.pydyna.dpfctl
   status|stop``.
4. The script runs with ``pydyna.dpf_python`` (default: the Python running Champion) through a
   small wrapper that calls ``dpf.connect_to_server(ip, port, as_global=True)`` and then runs the
   unchanged script, in the working folder, in Champion's clean environment with time, CPU, memory
   and file-size limits. A script changed after the approval is not run.
M3e.5 (4 Dec 2026): the run is an M3 run (run folder, guard with network, reviewer, bwrap with the
network shared, run.json, /undo); steps 1-4 below stay before it, the server is obtained after the approval.
5. The result: exit code, time, output (capped), the files the run wrote or changed in the working
   folder. Audit: path, SHA-256, server, exit code.

No sandbox yet (M3): a checked script still runs with the user's rights; the approval is the guard.
"""

from __future__ import annotations

import asyncio
import atexit
import dataclasses
import fcntl
import hashlib
import ipaddress
import json
import os
import queue
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agents import RunContextWrapper, function_tool

from champion.core.context import ChampionContext
from champion.execution import scripts as m3
from champion.execution.commands import Limits
from champion.policy.scope import PolicyDenied, check_path
from champion.policy.tool_policy import ToolRule, register
from champion.tools.guard import ToolError, requires, run_guarded_async

register(ToolRule("run_dpf_script", "edit", "Run a checked PyDPF script on the DPF server (Champion starts it)",
                  approval="always"))

DEFAULTS = {
    "dpf_server_command": "",  # the server start script, e.g. .../aisol/bin/linx64/Ans.Dpf.Grpc.sh
    "dpf_server_env": [],  # NAME=value strings for the server only, e.g. "ANSYS_DPF_ACCEPT_LA=Y"
    "dpf_grpc_mode": "mtls",  # the client's mode: mtls (DPF default) or insecure (DPF_DEFAULT_GRPC_MODE)
    "dpf_python": "",  # the Python that runs the script; empty: the Python running Champion
    "dpf_start_timeout_seconds": 600,  # Linux 1 Dec 2026: the server needed more than 120 s to start
    "dpf_run_timeout_seconds": 600,
    "dpf_max_memory_bytes": 0,  # address-space limit of the run; 0: execution.max_memory_bytes
    "dpf_server_idle_minutes": 120,  # T1.4b: stop the kept server after this idle time; 0: at Champion exit
    "dpf_server_state_dir": "",  # T1.4b: server.json, server.log; empty: ~/.champion/dpf_server
    "dpf_run_env": ["LD_LIBRARY_PATH"],  # T1.4d: copied from Champion's environment into the run (shared-library Python)
    "dpf_server_adopt": True,  # T1.4c: use the user's own running server of the same install (never stopped)
}
GRPC_MODES = ("mtls", "insecure")
ENV_ITEM = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
DPF_IMPORT = re.compile(r"^\s*(?:from\s+ansys\.dpf\b|import\s+ansys\.dpf\b)", re.MULTILINE)
PREVIEW_SUFFIXES = (".csv", ".txt", ".tsv", ".dat", ".json", ".log")
PREVIEW_LINES, PREVIEW_MAX_BYTES = 5, 200 * 1024 * 1024
SERVER_LINE = re.compile(r"server started on ip\s+(\S+)\s+and port\s+(\d+)(?:\s+with pid\s+(\d+))?", re.IGNORECASE)
# M3e.5: DPF runs use M3 (run folder, guard with network, reviewer, bwrap with the network shared); the
# prelude connects to Champion's DPF server under the guard, then M3 runs the script. WRAPPER is the T1.4a
# runner, kept for reference and dpfctl-free manual use only.
PRELUDE = ("import os\n"
           "from ansys.dpf import core as dpf\n"
           "dpf.connect_to_server(ip=os.environ['CHAMPION_DPF_IP'], port=int(os.environ['CHAMPION_DPF_PORT']), "
           "as_global=True)\n")
WRAPPER = ("import runpy, sys\n"
           "from ansys.dpf import core as dpf\n"
           "dpf.connect_to_server(ip=sys.argv[1], port=int(sys.argv[2]), as_global=True)\n"
           "script = sys.argv[3]\n"
           "sys.argv = [script]\n"
           "runpy.run_path(script, run_name='__main__')\n")


def config_problems(section: Mapping[str, Any]) -> list[str]:
    """Checks of the T1.4a keys of the pydyna section."""
    problems = []
    if not isinstance(section.get("dpf_server_command"), str):
        problems.append("pydyna.dpf_server_command must be a string (the DPF server start script)")
    env = section.get("dpf_server_env")
    if not isinstance(env, list) or not all(isinstance(item, str) and ENV_ITEM.match(item) for item in env):
        problems.append("pydyna.dpf_server_env must be a list of NAME=value strings")
    if section.get("dpf_grpc_mode") not in GRPC_MODES:
        problems.append(f"pydyna.dpf_grpc_mode must be one of {', '.join(GRPC_MODES)}")
    if not isinstance(section.get("dpf_python"), str):
        problems.append("pydyna.dpf_python must be a string (empty: the Python running Champion)")
    for key in ("dpf_start_timeout_seconds", "dpf_run_timeout_seconds"):
        value = section.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            problems.append(f"pydyna.{key} must be a positive number of seconds")
    idle = section.get("dpf_server_idle_minutes")
    if isinstance(idle, bool) or not isinstance(idle, (int, float)) or idle < 0:
        problems.append("pydyna.dpf_server_idle_minutes must be a number >= 0 (0: stop when Champion exits)")
    from champion.core.config import CHECK_ENV_FIXED

    names = section.get("dpf_run_env")
    if not isinstance(names, list) or not all(isinstance(n, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)
                                              for n in names):
        problems.append("pydyna.dpf_run_env must be a list of environment variable names")
    else:
        fixed = sorted(set(names) & set(CHECK_ENV_FIXED) | {n for n in names if n.startswith("DPF_DEFAULT_GRPC")})
        if fixed:
            problems.append(f"pydyna.dpf_run_env: {', '.join(fixed)} cannot be passed to the run (fixed by Champion)")
    if not isinstance(section.get("dpf_server_adopt"), bool):
        problems.append("pydyna.dpf_server_adopt must be true or false")
    if not isinstance(section.get("dpf_server_state_dir"), str):
        problems.append("pydyna.dpf_server_state_dir must be a string (empty: ~/.champion/dpf_server)")
    value = section.get("dpf_max_memory_bytes")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        problems.append("pydyna.dpf_max_memory_bytes must be a whole number >= 0 (0: execution.max_memory_bytes)")
    return problems


STATE_FILE, LOG_FILE, LOCK_FILE = "server.json", "server.log", "server.lock"
# Runs detached next to the server (stdlib only): stops it after the idle time; ends when the state
# file is gone or names another server, or when the server has ended.
WATCHDOG = r"""
import fcntl, json, os, signal, sys, time
state_path, idle, pgid = sys.argv[1], float(sys.argv[2]), int(sys.argv[3])
lock_path = os.path.join(os.path.dirname(state_path), "server.lock")
step = max(0.2, min(60.0, idle / 4))

def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a stopped server whose parent (a chat still open) has not collected it yet
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True

def stop(state):
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    for _ in range(50):
        if not alive(state["pid"]):
            break
        time.sleep(0.2)
    else:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass

while True:
    time.sleep(step)
    with open(lock_path, "a") as lock:  # the same lock as Champion: no stop while a chat decides or runs
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            with open(state_path) as f:
                state = json.load(f)
        except (OSError, ValueError):
            sys.exit(0)
        if state.get("pgid") != pgid:
            sys.exit(0)
        now = time.time()
        idle_too_long = now - float(state["last_used"]) > idle and now > float(state.get("busy_until") or 0)
        if not alive(state["pid"]) or idle_too_long:
            stop(state)
            try:
                os.remove(state_path)
            except OSError:
                pass
            sys.exit(0)
"""
_AT_EXIT: list[Path] = []  # state folders of servers to stop when Champion exits (idle 0)
_CHILDREN: list[subprocess.Popen] = []  # keeps the Popen objects (no "still running" warning)
REAP_SECONDS = 5.0  # T1.4h: how often the reaper collects start scripts that exited
_REAPER: list[threading.Thread] = []


def reap_children() -> int:
    """T1.4h (Linux 2 Dec 2026: stopped start scripts stayed <defunct> while the chat ran): collect every
    start script of ours that has exited (a stop by the watchdog, dpfctl or the user); returns how many."""
    done = 0
    for child in list(_CHILDREN):
        if child.poll() is not None:  # poll() waits for an exited child: no zombie is left
            _CHILDREN.remove(child)
            done += 1
    return done


def _reap_forever() -> None:
    while True:
        time.sleep(REAP_SECONDS)
        try:
            reap_children()
        except Exception:  # noqa: BLE001 - never stop the reaper
            pass


def _start_reaper() -> None:
    if not _REAPER or not _REAPER[0].is_alive():
        thread = threading.Thread(target=_reap_forever, name="champion-dpf-reaper", daemon=True)
        thread.start()
        _REAPER[:] = [thread]


def server_env(items: list[str]) -> dict[str, str]:
    """``pydyna.dpf_server_env`` (NAME=value strings) as a mapping (a list, so config replaces it whole)."""
    return dict(ENV_ITEM.match(item).groups() for item in items)


def state_dir(config: Any) -> Path:
    from champion.memory.storage import real_home

    configured = config.get("pydyna.dpf_server_state_dir") or ""
    folder = Path(os.path.expanduser(configured)) if configured else real_home() / ".champion" / "dpf_server"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


def read_state(folder: Path) -> dict | None:
    try:
        state = json.loads((folder / STATE_FILE).read_text())
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def _write_state(folder: Path, state: dict) -> None:
    tmp = folder / (STATE_FILE + ".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    os.chmod(tmp, 0o600)
    os.replace(tmp, folder / STATE_FILE)


def _alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # Linux: a zombie (stopped, not yet collected by its parent) is not alive
        return Path(f"/proc/{int(pid)}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def port_open(ip: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((ip, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def usable(state: dict | None, command: str | None = None) -> bool:
    """The recorded server is alive, answers on its port and (when given) was started with ``command``."""
    if not state or (command is not None and state.get("command") != command):
        return False
    return (_alive(state.get("pid", 0)) and is_server(int(state.get("pid", 0)))  # T1.4f: not a helper
            and port_open(state.get("ip", ""), state.get("port", 0)))


def _touch(folder: Path, busy_seconds: float = 0.0, end: str | None = None) -> str | None:
    """Record a use; ``busy_seconds`` adds a lease (returned), ``end`` removes one. T1.4f: one lease per
    run, so a run that ends never clears another run's lease (two chats at once)."""
    import uuid

    state = read_state(folder)
    if state is None:
        return None
    now = time.time()
    leases = {key: until for key, until in (state.get("leases") or {}).items() if until > now and key != end}
    lease = None
    if busy_seconds:
        lease = uuid.uuid4().hex
        leases[lease] = now + busy_seconds
    state.update(last_used=now, leases=leases, busy_until=max(leases.values(), default=0))
    _write_state(folder, state)
    return lease


def touch(folder: Path, busy_seconds: float = 0.0, end: str | None = None) -> str | None:
    """Record a use now; ``busy_seconds``: a lease for a run (the watchdog never stops a server in use)."""
    with open(folder / LOCK_FILE, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _touch(folder, busy_seconds, end)


def _kill_group(pgid: int, pid: int) -> None:
    if int(pgid or 0) <= 1 or int(pgid) == os.getpgrp():  # 0 = the caller's own group, 1 = init: never
        return
    try:
        os.killpg(int(pgid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    for _ in range(50):
        if not _alive(pid) or not _group_alive(pgid):
            return
        time.sleep(0.2)
    try:
        os.killpg(int(pgid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(int(pgid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    for child in list(_CHILDREN):  # reap our own child, else it stays a zombie that looks alive
        if child.pid == pgid and child.poll() is not None:
            _CHILDREN.remove(child)
            return False
    return True


def stop_server(folder: Path) -> str:
    """Stop the server recorded in ``folder`` and forget it."""
    reap_children()  # T1.4h
    state = read_state(folder)
    if state is None:
        return "no DPF server started by Champion is recorded"
    if not state.get("adopted"):  # T1.4c: a server the user started is only forgotten, never stopped
        _kill_group(state.get("pgid", 0), state.get("pid", 0))
    try:
        (folder / STATE_FILE).unlink()
    except OSError:
        pass
    if state.get("adopted"):
        return (f"forgot the DPF server at {state.get('ip')}:{state.get('port')} (pid {state.get('pid')}); "
                "you started it, so Champion did not stop it")
    return f"stopped the DPF server at {state.get('ip')}:{state.get('port')} (pid {state.get('pid')})"


def _stop_at_exit() -> None:
    for folder in list(_AT_EXIT):
        stop_server(folder)
        _AT_EXIT.remove(folder)


atexit.register(_stop_at_exit)


# ---------------------------------------------------------------- T1.4c: listening sockets (/proc, Linux)

SERVER_NAME = re.compile(r"^Ans\.Dpf\.Grpc(\.exe)?$")
SERVER_FILE = re.compile(r"^Ans\.Dpf\.Grpc(\.exe|\.sh)?$")  # T1.4f: the program or its start script


def _listening() -> dict[int, tuple[str, int]]:
    """Socket inode -> (ip, port) of every listening TCP socket (/proc/net/tcp and tcp6)."""
    found: dict[int, tuple[str, int]] = {}
    for name, size in (("tcp", 8), ("tcp6", 32)):
        try:
            lines = Path(f"/proc/net/{name}").read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 10 or parts[3] != "0A":  # 0A: LISTEN
                continue
            address, port = parts[1].split(":")
            raw = bytes.fromhex(address)
            raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))  # 32-bit words, little-endian
            ip = ipaddress.ip_address(raw) if size == 32 else ipaddress.IPv4Address(raw)
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            text = "127.0.0.1" if ip.is_unspecified else str(ip)
            found[int(parts[9])] = (text, int(port, 16))
    return found


def sockets_of(pids: list[int]) -> list[tuple[int, str, int]]:
    """(pid, ip, port) of the listening TCP sockets these processes hold."""
    listening = _listening()
    found = []
    for pid in pids:
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                link = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if link.startswith("socket:[") and int(link[8:-1]) in listening:
                found.append((pid, *listening[int(link[8:-1])]))
    return found


def _processes() -> list[tuple[int, int, int, list[str]]]:
    """(pid, uid, process group, argv) of every process that can be read."""
    rows = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            uid = os.stat(f"/proc/{name}").st_uid
            stat_text = Path(f"/proc/{name}/stat").read_text()
            argv = Path(f"/proc/{name}/cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        fields = stat_text.rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            continue
        rows.append((int(name), uid, int(fields[2]), [a.decode(errors="replace") for a in argv if a]))
    return rows


def group_sockets(pgid: int) -> list[tuple[int, str, int]]:
    """Listening sockets of the DPF server program in the group, never of a helper (T1.4f, Linux 2 Dec
    2026: a localhost port of another process of the group was taken; "service is currently unavailable")."""
    return sockets_of([pid for pid, _, group, args in _processes() if group == pgid and _server_program(args)])


def is_server(pid: int) -> bool:
    """The process runs the DPF server program or its start script (T1.4f)."""
    try:
        argv = [a.decode(errors="replace") for a in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if a]
    except (OSError, ValueError):
        return False
    return any(SERVER_FILE.match(os.path.basename(arg)) for arg in argv[:2])


def _server_program(argv: list[str]) -> str | None:
    """The real path of the DPF server program in a command line (the program or a script's first argument)."""
    for arg in argv[:2]:
        if SERVER_NAME.match(os.path.basename(arg)):
            return os.path.realpath(arg)
    return None


def own_servers(command: str) -> list[dict]:
    """The user's running DPF servers (Ans.Dpf.Grpc) of the same install as ``command`` that listen."""
    argv = shlex.split(command)
    install = os.path.dirname(os.path.realpath(argv[0])) if argv else None
    found = []
    for pid, uid, group, args in _processes():
        program = _server_program(args)
        if uid != os.getuid() or program is None or (install and os.path.dirname(program) != install):
            continue
        for _, ip, port in sockets_of([pid]):
            if port_open(ip, port):
                found.append({"ip": ip, "port": port, "pid": pid, "pgid": 0, "command": command, "adopted": True})
    return found


def start_server(command: str, env: Mapping[str, str], timeout: float, folder: Path, idle_seconds: float) -> dict:
    """Start the configured server detached and wait for "server started on ip ... and port ..." in its log."""
    argv = shlex.split(command)
    if not argv or not os.path.isabs(argv[0]) or not os.access(argv[0], os.X_OK) or not os.path.isfile(argv[0]):
        raise ToolError(f"pydyna.dpf_server_command must start with the absolute path of an executable script; "
                        f"{argv[0] if argv else '(empty)'} is not one")
    log_path = folder / LOG_FILE
    with open(log_path, "w") as log:  # the server writes here, not to a pipe: it outlives Champion
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   env={**os.environ, **dict(env)}, start_new_session=True, close_fds=True)
    _CHILDREN.append(process)
    _start_reaper()  # T1.4h
    deadline = time.monotonic() + timeout
    began = time.monotonic()
    while True:
        text = log_path.read_text(errors="replace")
        match = SERVER_LINE.search(text)
        if match:
            ip, port, pid = match.group(1), int(match.group(2)), int(match.group(3) or process.pid)
            break
        found = [s for s in group_sockets(process.pid) if port_open(s[1], s[2])]  # T1.4c: no line needed
        if found:
            pid, ip, port = found[0]
            break
        if process.poll() is not None or time.monotonic() > deadline:
            stopped = process.poll() is not None
            _kill_group(process.pid, process.pid)
            try:
                process.wait(timeout=5)  # collect it (no <defunct> script left behind)
            except subprocess.TimeoutExpired:
                pass
            text = log_path.read_text(errors="replace")  # what it wrote until it ended
            tail = "\n".join(text.splitlines()[-10:]) or "(no output)"
            why = ("stopped before it printed its address" if stopped
                   else f"neither printed its address nor listened on a port in {timeout:.0f} s "
                        "(pydyna.dpf_start_timeout_seconds)")
            raise ToolError(f"the DPF server {why} (expected 'server started on ip ... and port ...'); "
                            f"its last output:\n{tail}")
        time.sleep(0.5)
    now = time.time()
    state = {"ip": ip, "port": port, "pid": pid, "pgid": process.pid, "command": command, "started": now,
             "last_used": now, "idle_seconds": idle_seconds, "start_seconds": round(time.monotonic() - began, 1)}
    _write_state(folder, state)
    if idle_seconds > 0:
        subprocess.Popen([sys.executable, "-c", WATCHDOG, str(folder / STATE_FILE), str(idle_seconds),
                          str(process.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    elif folder not in _AT_EXIT:
        _AT_EXIT.append(folder)
    return state


def obtain_server(context: ChampionContext, command: str, busy_seconds: float) -> tuple[dict, bool]:
    """The running server (reused: True) or a new one, leased for one run; one decision at a time (file lock)."""
    reap_children()  # T1.4h
    folder = state_dir(context.config)
    idle = float(context.config.get("pydyna.dpf_server_idle_minutes")) * 60
    with open(folder / LOCK_FILE, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(folder)
        if usable(state, command if command.strip() else None):
            lease = _touch(folder, busy_seconds)
            return {**(read_state(folder) or state), "lease": lease}, True
        if not command.strip():
            raise ToolError("not run: pydyna.dpf_server_command is not set in config.yaml (the DPF server start "
                            "script, for example .../aisol/bin/linx64/Ans.Dpf.Grpc.sh); tell the user")
        if state is not None:  # dead, not answering or another command: stop what is left, start anew
            stop_server(folder)
        if context.config.get("pydyna.dpf_server_adopt"):
            own = own_servers(command)
            if own:  # T1.4c: the user's own server; never stopped by Champion, no watchdog
                now = time.time()
                state = {**own[0], "started": now, "last_used": now, "idle_seconds": 0}
                _write_state(folder, state)
                lease = _touch(folder, busy_seconds)
                return {**(read_state(folder) or state), "lease": lease}, True
        env = server_env(context.config.get("pydyna.dpf_server_env") or [])
        state = start_server(command, env, float(context.config.get("pydyna.dpf_start_timeout_seconds")),
                             folder, idle)
        lease = _touch(folder, busy_seconds)
        return {**(read_state(folder) or state), "lease": lease}, False


def main(argv: list[str] | None = None) -> int:
    """``python -m champion.specialists.pydyna.dpfctl status|stop [--state-dir DIR]``."""
    import argparse

    parser = argparse.ArgumentParser(prog="python -m champion.specialists.pydyna.dpfctl")
    parser.add_argument("action", choices=("status", "stop"))
    parser.add_argument("--state-dir", default="")
    args = parser.parse_args(argv)
    folder = state_dir({"pydyna.dpf_server_state_dir": args.state_dir})
    if args.action == "stop":
        print(stop_server(folder))
        return 0
    state = read_state(folder)
    if not usable(state):
        print("no DPF server started by Champion is running")
        return 1
    idle = time.time() - float(state["last_used"])
    limit = float(state.get("idle_seconds") or 0)
    stops = f"stops after {limit / 60:.0f} min idle" if limit else "stops when that Champion exits"
    if state.get("adopted"):
        stops = "started by you; Champion never stops it"
    print(f"DPF server at {state['ip']}:{state['port']} (pid {state['pid']}); idle {idle / 60:.1f} min; {stops}")
    return 0


def _digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def _snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    found = {}
    for entry in os.scandir(folder):
        if entry.is_file(follow_symlinks=False):
            info = entry.stat(follow_symlinks=False)
            found[entry.name] = (info.st_mtime_ns, info.st_size)
    return found


def input_paths(text: str) -> list[str]:
    """T1.4j: the absolute paths written as plain strings in the script; CR-23.2 moved the code to
    execution/scripts.py (literal_paths), where every script tool checks them."""
    from champion.execution.scripts import literal_paths

    return literal_paths(text)


DPF_PATH_CALLS = {"DataSources": (0, "result_path"), "set_result_file_path": (0, "filepath"),
                  "add_file_path": (0, "filepath"), "Model": (0, "data_sources"),
                  "load_simulation": (0, "data_sources"), "add_upstream": (None, None)}


def computed_dpf_paths(text: str) -> list[str]:
    """T1.5a-D (U2): DPF calls whose result-file path is not a string literal (a computed path), as
    "line N: call(...)". The DPF server opens these paths itself, outside the sandbox and the guard, so only
    literal paths (checked against the user's access before the prompt) are allowed - also with a yes."""
    import ast

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []  # check_dpf_script reports it

    def literal(arg) -> bool:  # "x", Path("x"), str(Path("x")), or a module-level name bound once to one
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return True
        if isinstance(arg, ast.Name):
            return arg.id in constants
        if isinstance(arg, ast.Call) and len(arg.args) == 1 and not arg.keywords:
            name = arg.func.attr if isinstance(arg.func, ast.Attribute) else getattr(arg.func, "id", "")
            return name in ("str", "Path", "PurePath", "PosixPath") and literal(arg.args[0])
        return False

    assigned: dict[str, int] = {}
    for node in ast.walk(tree):  # a name assigned more than once anywhere is not a constant
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
            node, (ast.AugAssign, ast.AnnAssign, ast.For, ast.NamedExpr)) else []
        for target in targets:
            for name in ast.walk(target):
                if isinstance(name, ast.Name):
                    assigned[name.id] = assigned.get(name.id, 0) + 1
    constants: set[str] = set()
    for node in tree.body:  # module level, in order
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and assigned.get(node.targets[0].id) == 1 and literal(node.value)):
            constants.add(node.targets[0].id)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name not in DPF_PATH_CALLS or DPF_PATH_CALLS[name][0] is None:
            continue
        index, keyword = DPF_PATH_CALLS[name]
        args = [node.args[index]] if len(node.args) > index else []
        args += [k.value for k in node.keywords if k.arg == keyword]
        for arg in args:
            if name in ("Model", "load_simulation") and isinstance(arg, ast.Name):
                continue  # a DataSources object made earlier (its own call is checked)
            if not literal(arg):
                found.append(f"line {node.lineno}: {name}(...) with a computed path")
    return found


def review_facts(paths: list[str]) -> str:
    """M3b.1: what Champion itself does around a DPF run (for the reviewer); no server state, so the review
    record stays the same from run to run."""
    checked = (f" Champion checked that the user's access rights allow reading the paths the script names: "
               f"{', '.join(paths)}." if paths else "")
    return ("This is a saved PyDPF script that the user asked to run by name (run_dpf_script). Before it runs, "
            "Champion itself connects it to Champion's own DPF server (gRPC); that connection is expected and is "
            "made by Champion, not by the script. The DPF server reads the result files the script names." + checked
            + " The script itself can write only in its run folder (Champion's guard and OS sandbox).")


def run_env(context: ChampionContext, mode: str) -> dict[str, str]:
    """Variables for the run: ``pydyna.dpf_run_env`` names from Champion's environment (for example
    LD_LIBRARY_PATH: Linux 1 Dec 2026, "libpython3.11.so.1.0: cannot open shared object file" in the
    clean environment) and DPF_DEFAULT_GRPC_MODE for insecure mode."""
    names = context.config.get("pydyna.dpf_run_env") or []
    env = {name: os.environ[name] for name in names if name in os.environ}
    if mode == "insecure":
        env["DPF_DEFAULT_GRPC_MODE"] = "insecure"
    return env


def preview(file: Path) -> str:
    """T1.4e: line count and first lines of a written text file, as they are (so the answer quotes the file)."""
    if file.suffix.lower() not in PREVIEW_SUFFIXES or file.stat().st_size > PREVIEW_MAX_BYTES:
        return ""
    first, count = [], 0
    with open(file, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            count += 1
            if count <= PREVIEW_LINES:
                first.append(line.rstrip("\n")[:300])
    return f"{file.name}: {count} lines; first {len(first)}:\n" + "\n".join(first)


def _python(context: ChampionContext) -> str:
    python = context.config.get("pydyna.dpf_python") or sys.executable
    if not os.path.isabs(python) or not os.access(python, os.X_OK):
        raise ToolError(f"pydyna.dpf_python must be the absolute path of a Python; {python} is not one")
    return python


async def _checks(ctx: Any, file: Path) -> list[str]:
    """Problems of check_dpf_script and code_check on the file as it is now (empty: both pass)."""
    from champion.specialists.pydyna import guard
    from champion.specialists.pydyna.tools import installed_dpf_catalog, script_check
    from champion.tools.checks import code_check

    problems = []
    try:
        data = json.loads(script_check(ctx.context, installed_dpf_catalog(), str(file), None))
    except (ToolError, ValueError) as exc:
        data = {"ok": False, "error": str(exc)}
    if not (isinstance(data, dict) and data.get("ok") is True):
        problems.append("check_dpf_script: " + json.dumps(data)[:1500])
    out = str(await code_check.on_invoke_tool(ctx, json.dumps({"paths": [str(file)]})))
    rows = [guard.CHECK_ROW.match(line) for line in out.splitlines()]
    if not any(row and row.group(1) == "OK" and row.group(2) == str(file) for row in rows):
        problems.append("code_check: " + out[:800])
    return problems


async def run_script(ctx: Any, path: str, audit: dict) -> str:
    from champion.specialists.pydyna import guard

    context: ChampionContext = ctx.context
    folder = Path(check_path(context.level, context.working_directory, ".", "edit"))
    file = Path(check_path(context.level, context.working_directory, path, "read"))
    if folder not in file.parents:
        raise ToolError(f"{file} is not in the working folder {folder}; only scripts there are run")
    problem = guard.path_problem(file)
    if problem:
        raise ToolError(problem)
    if not file.is_file():
        raise ToolError(f"{file} does not exist; save the script first (file_create)")
    audit["path"] = str(file)
    if not DPF_IMPORT.search(file.read_text(errors="replace")):  # T1.4e: routing sends any "run x.py" here
        hint = ""
        if re.search(r"^\s*(?:from|import)\s+ansys\.dyna\.core\b", file.read_text(errors="replace"), re.MULTILINE):
            hint = (f"; it imports ansys.dyna.core: a PyDyna deck script runs with run_pydyna_script "
                    f"(ask: Run the PyDyna script {file.name})")  # T1.4g
        raise ToolError(f"not run: {file.name} is not a PyDPF script (it does not import ansys.dpf); "
                        f"run_dpf_script runs only PyDPF scripts{hint}")
    problems = await _checks(ctx, file)
    if problems:
        raise ToolError("not run: the script does not pass the checks now; fix it first.\n" + "\n".join(problems))
    paths = input_paths(file.read_text(errors="replace"))  # T1.4j
    computed = computed_dpf_paths(file.read_text(errors="replace"))  # T1.5a-D (U2)
    if computed:
        raise ToolError(f"not run: {file.name} gives the DPF server a computed result-file path "
                        f"({'; '.join(computed[:5])}). The DPF server reads these files itself, outside the sandbox, "
                        "so only literal paths that Champion checks against your access are allowed - an approval "
                        "cannot allow this. Write the result-file path as a literal string.")
    audit["requested_paths"] = paths[:50]  # T1.5a-D: what the DPF server is asked to read (server reads unseen)
    for value in paths:
        try:
            check_path(context.level, context.working_directory, value, "read")
        except PolicyDenied as exc:
            raise ToolError(f"not run: {file.name} names {value}, which the DPF server would read for the script, "
                            f"but your access level does not allow reading it: {exc}") from None
    command = context.config.get("pydyna.dpf_server_command") or ""
    recorded = read_state(state_dir(context.config))
    running = recorded if usable(recorded, command if command.strip() else None) else None
    if running is None and not command.strip():
        raise ToolError("not run: pydyna.dpf_server_command is not set in config.yaml (the DPF server start script, "
                        "for example .../aisol/bin/linx64/Ans.Dpf.Grpc.sh); tell the user")
    python = _python(context)
    mode = context.config.get("pydyna.dpf_grpc_mode")
    limits = Limits.from_config(context.config)
    memory = int(context.config.get("pydyna.dpf_max_memory_bytes") or 0) or limits.memory_bytes
    limits = dataclasses.replace(limits, timeout_seconds=float(context.config.get("pydyna.dpf_run_timeout_seconds")),
                                 memory_bytes=memory)
    own = [] if running or not context.config.get("pydyna.dpf_server_adopt") else own_servers(command)
    if running:  # T1.4d: the note names the server that will be used (Linux: it said "started now" wrongly)
        where = f"running at {running['ip']}:{running['port']}"
        if running.get("adopted"):
            where += " (your own server; Champion never stops it)"
    elif own:
        where = f"your own server at {own[0]['ip']}:{own[0]['port']} (pid {own[0]['pid']}; Champion never stops it)"
    else:
        where = f"started now with {command}; starting can take several minutes"
    audit.update({"grpc_mode": mode})
    lease = limits.timeout_seconds + 60  # the run's time limit and a margin
    folder_state = state_dir(context.config)

    def prepare(c: ChampionContext) -> m3.Prepared:  # M3e.5: after the approval and the hash check
        server, reused = obtain_server(c, command, lease)
        address = f"{server['ip']}:{server['port']}"
        idle = float(server.get("idle_seconds") or 0)
        keeps = f"kept running; stops after {idle / 60:.0f} min without a run" if idle else "stops when Champion exits"
        if server.get("adopted"):
            keeps = "your own server; Champion never stops it"
        started = f"{'already running, reused' if reused else 'started by Champion now'}; {keeps}"
        audit["server"] = address
        env = {**run_env(c, mode), "CHAMPION_DPF_IP": str(server["ip"]), "CHAMPION_DPF_PORT": str(server["port"])}
        return m3.Prepared(env, (f"on the DPF server {address} ({started}, gRPC mode {mode})",),
                           lambda: touch(folder_state, end=server.get("lease")))  # the lease ends; idle starts

    backend = m3.ExecutionBackend("host Python (PyDPF)", (".py",), python,
                                  tuple(context.config.get("pydyna.dpf_run_env") or ()), allow_network=True)
    spec = m3.ScriptRun("run_dpf_script", backend, reviewer=m3.default_reviewer(context), prepare=prepare,
                        review_notes=review_facts(paths),  # M3b.1
                        note=f"PyDPF script on the DPF server ({where}); gRPC mode {mode}; time limit "
                             f"{limits.timeout_seconds:.0f} s; the script's files are written in the run folder",
                        prelude=PRELUDE, prelude_label="connect to the DPF server", limits=lambda c: limits)
    return await asyncio.to_thread(m3.run_script, context, str(file), spec, audit)


@function_tool(is_enabled=requires("edit"))
async def run_dpf_script(ctx: RunContextWrapper[ChampionContext], path: str) -> str:
    """Run a saved PyDPF script on the DPF server, with the user's approval (T1.4a). Champion checks the
    script again (check_dpf_script, code_check), asks the user, starts the DPF server if this chat has
    none (its ip and port are found automatically) and returns the exit code, the output and the files
    the run wrote in its run folder (M3e.5: run folder, guard, reviewer, OS sandbox with the network for
    the server). Never ask the user for an ip or port.

    Args:
        path: The .py script in the working folder (relative paths start there).
    """
    audit: dict = {"path": path}
    return await run_guarded_async(ctx, "run_dpf_script", audit, lambda: run_script(ctx, path, audit))

