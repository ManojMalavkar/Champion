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
3. After the yes: the DPF server is started once per chat (``pydyna.dpf_server_command`` with
   ``pydyna.dpf_server_env``, e.g. the licence variables); its ip and port are read from its own
   output. Later runs in the chat reuse it; it is stopped when Champion exits.
4. The script runs with ``pydyna.dpf_python`` (default: the Python running Champion) through a
   small wrapper that calls ``dpf.connect_to_server(ip, port, as_global=True)`` and then runs the
   unchanged script, in the working folder, in Champion's clean environment with time, CPU, memory
   and file-size limits. A script changed after the approval is not run.
5. The result: exit code, time, output (capped), the files the run wrote or changed in the working
   folder. Audit: path, SHA-256, server, exit code.

No sandbox yet (M3): a checked script still runs with the user's rights; the approval is the guard.
"""

from __future__ import annotations

import asyncio
import atexit
import dataclasses
import hashlib
import json
import os
import queue
import re
import shlex
import signal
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
from champion.execution.approval import ApprovalRequest, ask
from champion.execution.commands import Limits, run_steps
from champion.policy.scope import check_path
from champion.policy.tool_policy import ToolRule, register
from champion.tools.guard import ToolError, requires, run_guarded_async

register(ToolRule("run_dpf_script", "edit", "Run a checked PyDPF script on the DPF server (Champion starts it)",
                  approval="always"))

DEFAULTS = {
    "dpf_server_command": "",  # the server start script, e.g. .../aisol/bin/linx64/Ans.Dpf.Grpc.sh
    "dpf_server_env": [],  # NAME=value strings for the server only, e.g. "ANSYS_DPF_ACCEPT_LA=Y"
    "dpf_grpc_mode": "mtls",  # the client's mode: mtls (DPF default) or insecure (DPF_DEFAULT_GRPC_MODE)
    "dpf_python": "",  # the Python that runs the script; empty: the Python running Champion
    "dpf_start_timeout_seconds": 120,
    "dpf_run_timeout_seconds": 600,
    "dpf_max_memory_bytes": 0,  # address-space limit of the run; 0: execution.max_memory_bytes
}
GRPC_MODES = ("mtls", "insecure")
ENV_ITEM = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
SERVER_LINE = re.compile(r"server started on ip\s+(\S+)\s+and port\s+(\d+)", re.IGNORECASE)
WRAPPER = ("import runpy, sys\n"
           "from ansys.dpf import core as dpf\n"
           "dpf.connect_to_server(ip=sys.argv[1], port=int(sys.argv[2]), as_global=True)\n"
           "script = sys.argv[3]\n"
           "sys.argv = [script]\n"
           "runpy.run_path(script, run_name='__main__')\n")
_STATE = "_pydyna_dpf_server"  # attribute on the session's ChampionContext
_RUNNING: list["DpfServer"] = []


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
    value = section.get("dpf_max_memory_bytes")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        problems.append("pydyna.dpf_max_memory_bytes must be a whole number >= 0 (0: execution.max_memory_bytes)")
    return problems


@dataclasses.dataclass
class DpfServer:
    """A DPF server process started by Champion; ip and port from its own output."""
    process: subprocess.Popen
    ip: str
    port: int
    command: str
    output: deque = dataclasses.field(default_factory=lambda: deque(maxlen=40))

    @property
    def alive(self) -> bool:
        return self.process.poll() is None

    @property
    def address(self) -> str:
        return f"{self.ip}:{self.port}"

    def stop(self) -> None:
        if self.alive:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
                self.process.wait(timeout=10)
            except (ProcessLookupError, PermissionError):
                pass
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.process.wait(timeout=10)
        if self in _RUNNING:
            _RUNNING.remove(self)


def stop_all() -> None:
    """Stop every DPF server Champion started (at exit)."""
    for server in list(_RUNNING):
        server.stop()


atexit.register(stop_all)


def server_env(items: list[str]) -> dict[str, str]:
    """``pydyna.dpf_server_env`` (NAME=value strings) as a mapping (a list, so config replaces it whole)."""
    return dict(ENV_ITEM.match(item).groups() for item in items)


def start_server(command: str, env: Mapping[str, str], timeout: float) -> DpfServer:
    """Start the configured server and wait for its "server started on ip ... and port ..." line."""
    argv = shlex.split(command)
    if not argv or not os.path.isabs(argv[0]) or not os.access(argv[0], os.X_OK) or not os.path.isfile(argv[0]):
        raise ToolError(f"pydyna.dpf_server_command must start with the absolute path of an executable script; "
                        f"{argv[0] if argv else '(empty)'} is not one")
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors="replace", bufsize=1, env={**os.environ, **dict(env)},
                               start_new_session=True)
    lines: queue.Queue = queue.Queue()
    recent: deque = deque(maxlen=40)

    def read() -> None:  # keeps the pipe drained for the whole life of the server
        for line in process.stdout:
            recent.append(line.rstrip("\n"))
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, name="dpf-server-output", daemon=True).start()
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        try:
            line = lines.get(timeout=max(left, 0.01)) if left > 0 else None
        except queue.Empty:
            line = None
            left = 0
        if line is None:
            stopped = process.poll() is not None
            server = DpfServer(process, "", 0, command, recent)
            server.stop()
            tail = "\n".join(list(recent)[-10:]) or "(no output)"
            why = "stopped before it printed its address" if stopped else f"printed no address in {timeout:.0f} s"
            raise ToolError(f"the DPF server {why} (expected 'server started on ip ... and port ...'); "
                            f"its last output:\n{tail}")
        match = SERVER_LINE.search(line)
        if match:
            server = DpfServer(process, match.group(1), int(match.group(2)), command, recent)
            _RUNNING.append(server)
            return server


def session_server(context: ChampionContext) -> DpfServer | None:
    server = getattr(context, _STATE, None)
    return server if server is not None and server.alive else None


def _digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def _snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    found = {}
    for entry in os.scandir(folder):
        if entry.is_file(follow_symlinks=False):
            info = entry.stat(follow_symlinks=False)
            found[entry.name] = (info.st_mtime_ns, info.st_size)
    return found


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
    digest = _digest(file)
    problems = await _checks(ctx, file)
    if problems:
        raise ToolError("not run: the script does not pass the checks now; fix it first.\n" + "\n".join(problems))
    command = context.config.get("pydyna.dpf_server_command") or ""
    server = session_server(context)
    if server is None and not command.strip():
        raise ToolError("not run: pydyna.dpf_server_command is not set in config.yaml (the DPF server start script, "
                        "for example .../aisol/bin/linx64/Ans.Dpf.Grpc.sh); tell the user")
    python = _python(context)
    mode = context.config.get("pydyna.dpf_grpc_mode")
    limits = Limits.from_config(context.config)
    memory = int(context.config.get("pydyna.dpf_max_memory_bytes") or 0) or limits.memory_bytes
    limits = dataclasses.replace(limits, timeout_seconds=float(context.config.get("pydyna.dpf_run_timeout_seconds")),
                                 memory_bytes=memory)
    where = f"running at {server.address}" if server else f"started now with {command}"
    audit.update({"sha256": digest, "grpc_mode": mode})
    ask(context, ApprovalRequest(
        "run_dpf_script", python, (python, "-c", "<connect to the DPF server, then run the script>", str(file)),
        "check", str(folder), context.level.name, (str(file),),
        note=(f"runs the PyDPF script {file.name} (SHA-256 {digest[:16]}...) on the DPF server ({where}); "
              f"gRPC mode {mode}; time limit {limits.timeout_seconds:.0f} s")))
    if server is None:
        env = server_env(context.config.get("pydyna.dpf_server_env") or [])
        server = await asyncio.to_thread(start_server, command, env,
                                         float(context.config.get("pydyna.dpf_start_timeout_seconds")))
        setattr(context, _STATE, server)
        started = "started by Champion for this chat"
    else:
        started = "started by Champion earlier in this chat"
    audit["server"] = server.address
    if _digest(file) != digest:
        raise ToolError(f"not run: {file.name} changed after the approval; check it again")
    before = _snapshot(folder)
    result = await asyncio.to_thread(run_steps, [[python, "-c", WRAPPER, server.ip, str(server.port), str(file)]],
                                     str(folder), limits, {"DPF_DEFAULT_GRPC_MODE": mode} if mode == "insecure" else {},
                                     executables=[python])
    after = _snapshot(folder)
    written = sorted(name for name, stamp in after.items() if before.get(name) != stamp)
    audit.update({"exit_code": result.exit_code, "timed_out": result.timed_out})
    lines = [f"run_dpf_script: {file.name} (SHA-256 {digest[:16]}...) on the DPF server {server.address} "
             f"({started}, gRPC mode {mode})",
             f"exit code {result.exit_code}, {result.seconds:.1f} s"]
    if result.stdout:
        lines.append(result.stdout.rstrip("\n"))
    if result.stderr:
        lines += ["[stderr]", result.stderr.rstrip("\n")]
    if result.truncated:
        lines.append(f"[output cut: first {limits.output_chars} characters shown]")
    if result.timed_out:
        lines.append(f"[stopped at the time limit of {limits.timeout_seconds:.0f} s]")
    lines.append("Files written or changed in the working folder: " + (", ".join(written) or "none"))
    ok = result.exit_code == 0 and not result.timed_out
    lines.append(f"Run: {'PASSED' if ok else 'FAILED'}")
    return "\n".join(lines)


@function_tool(is_enabled=requires("edit"))
async def run_dpf_script(ctx: RunContextWrapper[ChampionContext], path: str) -> str:
    """Run a saved PyDPF script on the DPF server, with the user's approval (T1.4a). Champion checks the
    script again (check_dpf_script, code_check), asks the user, starts the DPF server if this chat has
    none (its ip and port are found automatically) and returns the exit code, the output and the files
    the run wrote in the working folder. Never ask the user for an ip or port.

    Args:
        path: The .py script in the working folder (relative paths start there).
    """
    audit: dict = {"path": path}
    return await run_guarded_async(ctx, "run_dpf_script", audit, lambda: run_script(ctx, path, audit))
