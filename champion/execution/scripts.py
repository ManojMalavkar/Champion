"""M3a: generated scripts run after a static check and the user's approval, in a run folder.

Order of one run (``run_script``):

1. The script is read once (UTF-8, at most ``MAX_SCRIPT_BYTES``) and its SHA-256 taken.
2. Static check (``python_findings``, AST) plus the tool's extra checks: an ``error`` finding
   refuses the run before any prompt. Denied: starting programs, signalling processes, native
   code, evaluating strings, deleting files, network modules.
3. Approval every run (class ``check``): interpreter, script, SHA-256, run folder, findings. The
   fingerprint covers the hash (``note``).
4. The file is read again: another SHA-256 refuses the run. The checked bytes are copied into a
   new run folder ``<working folder>/<execution.scripts.runs_folder>/<date-time>-<name>-<sha8>``.
5. The backend's interpreter runs a small guard first (Python audit hook: no new processes, no
   sockets unless the backend allows them, no write, delete or rename outside the run folder;
   bytecode writing off, ``TMPDIR`` inside the run folder), then the script (``runpy``), with the
   4a executor: no shell, clean environment plus the backend's names, limits, group kill.
6. ``run.log`` (output) and ``run.json`` (hash, command, exit code, time, files) are written; the
   result lists the files written with the line count and first lines of text files.

Limits (documented in PLAN M3a): the guard does not limit reads, and an audit hook is not a sandbox
(native code could pass it; the static check refuses ctypes and cffi). The reviewer agent is M3b.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import re
import shlex
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from agents import RunContextWrapper, function_tool

from champion.core.context import ChampionContext
from champion.execution.approval import ApprovalRequest, ask
from champion.execution.commands import Limits, run_steps
from champion.policy.scope import PolicyDenied, check_path
from champion.tools.guard import ToolError

MAX_SCRIPT_BYTES = 1024 * 1024
PREVIEW_SUFFIXES = (".csv", ".txt", ".tsv", ".dat", ".json", ".log", ".k", ".key", ".dyn", ".inc")
PREVIEW_LINES, PREVIEW_MAX_BYTES, MAX_LISTED = 5, 200 * 1024 * 1024, 50
RUN_FILES = (".champion_reads.json", "run.log", "run.json")
NAME = re.compile(r"[^A-Za-z0-9_.-]+")

DENIED_MODULES = {"subprocess", "pty", "ctypes", "cffi", "socket", "multiprocessing", "importlib", "urllib",
                  "http", "requests", "ftplib", "smtplib", "telnetlib", "paramiko", "asyncio.subprocess"}
DENIED_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}
DENIED_ATTRIBUTES = {  # module -> functions
    "os": {"system", "popen", "fork", "forkpty", "kill", "killpg", "remove", "unlink", "rmdir", "removedirs",
           "execv", "execve", "execl", "execle", "execlp", "execlpe", "execvp", "execvpe", "spawnl", "spawnle",
           "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "posix_spawn", "posix_spawnp",
           "startfile", "putenv"},
    "shutil": {"rmtree"},
}
DENIED_METHODS = {"unlink", "rmdir"}  # Path.unlink() / Path.rmdir() on any object


@dataclass(frozen=True)
class Finding:
    level: str  # error | warning
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.level.upper()} line {self.line}: {self.message}"


@dataclass(frozen=True)
class ExecutionBackend:
    """How a script of one language runs (M3a: host Python; M3d: ANSA, META, PRIMER)."""
    name: str
    suffixes: tuple[str, ...]
    interpreter: str  # absolute path
    env_names: tuple[str, ...] = ()
    allow_network: bool = False

    def describe(self) -> str:
        return f"{self.name} ({self.interpreter})"


def host_python(context: ChampionContext, interpreter: str | None = None, env_names: Iterable[str] | None = None,
                allow_network: bool = False, name: str = "host Python") -> ExecutionBackend:
    """The host Python backend: ``execution.scripts.python`` (empty: Champion's Python)."""
    python = interpreter or context.config.get("execution.scripts.python") or sys.executable
    if not os.path.isabs(python) or not os.access(python, os.X_OK):
        raise ToolError(f"the Python for script runs must be an absolute path to an executable: {python}")
    names = tuple(env_names if env_names is not None else (context.config.get("execution.scripts.env") or []))
    return ExecutionBackend(name, (".py",), python, names, allow_network)


# ------------------------------------------------------------------ static check

def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def python_findings(text: str, allow_network: bool = False) -> list[Finding]:
    """Static check of a Python script (nothing is run)."""
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [Finding("error", exc.lineno or 0, f"syntax error: {exc.msg}")]
    denied = DENIED_MODULES - ({"socket", "urllib", "http", "requests"} if allow_network else set())
    found: list[Finding] = []
    aliases: dict[str, str] = {}  # local name -> module.function for "from os import system as s"

    def module_denied(name: str) -> bool:
        return any(name == m or name.startswith(m + ".") for m in denied)

    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Import):
            for alias in node.names:
                if module_denied(alias.name):
                    found.append(Finding("error", line, f"import {alias.name} is not allowed in a script run"))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module_denied(module):
                found.append(Finding("error", line, f"from {module} import ... is not allowed in a script run"))
            for alias in node.names:
                if module in DENIED_ATTRIBUTES and alias.name in DENIED_ATTRIBUTES[module] | {"*"}:
                    found.append(Finding("error", line, f"from {module} import {alias.name} is not allowed"))
                aliases[alias.asname or alias.name] = f"{module}.{alias.name}"
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            name = aliases.get(name, name)
            module, _, function = name.rpartition(".")
            if name in DENIED_CALLS:
                found.append(Finding("error", line, f"{name}() is not allowed in a script run"))
            elif module in DENIED_ATTRIBUTES and function in DENIED_ATTRIBUTES[module]:
                found.append(Finding("error", line, f"{name}() is not allowed in a script run"))
            elif isinstance(node.func, ast.Attribute) and node.func.attr in DENIED_METHODS:
                found.append(Finding("error", line, f".{node.func.attr}() deletes files; not allowed in a script run"))
            elif name in ("getattr", "builtins.getattr") and len(node.args) >= 2 and \
                    isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str) and \
                    (node.args[1].value in DENIED_CALLS or any(node.args[1].value in f for f in DENIED_ATTRIBUTES.values())):
                found.append(Finding("error", line, f"getattr(..., {node.args[1].value!r}) is not allowed"))
    return sorted(set(found), key=lambda f: (f.line, f.message))


# ------------------------------------------------------------------ runtime guard

GUARD = r"""
import os, sys, runpy
run, script, network = os.path.realpath(sys.argv[1]), sys.argv[2], sys.argv[3] == "1"
prelude = sys.argv[4] if len(sys.argv) > 4 else ""  # M3e.5: Champion's own code, run under this guard
sys.dont_write_bytecode = True
WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
DEVICES = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"}
PROCESSES = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
             "pty.spawn", "os.kill", "os.killpg", "os.startfile"}
NETWORK = {"socket.connect", "socket.bind", "socket.sendto", "socket.getaddrinfo"}
# CR-23.9 (T1.5a-M0): reads limited to the run's inputs when Champion says so (taken out of the environment
# before the script starts); system folders and Champion's Python stay readable
_allow = os.environ.pop("CHAMPION_READ_ALLOW", None)
ALLOW = None if _allow is None else {os.path.realpath(p) for p in __import__("json").loads(_allow)}
SYSTEM = ("/usr/", "/lib/", "/lib64/", "/etc/", "/proc/", "/sys/", "/dev/")

def inside(path):
    try:
        real = os.path.realpath(os.fsdecode(path))
    except (TypeError, ValueError):
        return False
    return real == run or real.startswith(run + os.sep) or real in DEVICES

def deny(what):
    raise PermissionError(f"Champion guard: {what} is not allowed in a script run (only inside the run folder {run})")

def hook(event, args):
    if event in PROCESSES:
        deny(event)
    if event in NETWORK and not network:
        deny(event)
    if event == "open" and args and not isinstance(args[0], int):
        flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
        mode = args[1] if len(args) > 1 and isinstance(args[1], str) else ""
        if flags & WRITE or any(c in mode for c in "wax+"):
            if not inside(args[0]):
                deny(f"writing {args[0]}")
        else:
            if ALLOW is not None and not read_allowed(args[0]):  # CR-23.9
                raise PermissionError(f"Champion guard: reading {args[0]} is not allowed in this run (it is not an "
                                      "input Champion bound to the run)")
            note_read(args[0])  # CR-23.5
    elif event in ("os.remove", "os.rmdir", "shutil.rmtree", "os.truncate", "os.mkdir", "os.chmod", "os.chown",
                   "os.utime", "os.symlink", "os.link"):
        if args and not isinstance(args[0], int) and not inside(args[0]):
            deny(f"{event} of {args[0]}")
    elif event in ("os.rename", "shutil.move", "shutil.copyfile", "shutil.copytree") and len(args) > 1:
        if not inside(args[1]) or (event in ("os.rename", "shutil.move") and not inside(args[0])):
            deny(f"{event} of {args[0]} to {args[1]}")

# CR-23.5 (T1.5a): Python-level read log (partial: not native code, not the DPF server; in the script's own
# process, so not tamper-proof); Champion's Python and packages are left out
import atexit, json
READS = []
SKIP_READ = tuple(sorted({p for p in (sys.prefix, sys.base_prefix, sys.exec_prefix) if p}))

def note_read(path):
    if len(READS) >= 2000:
        return
    try:
        real = os.path.realpath(os.fsdecode(path))
    except (TypeError, ValueError):
        return
    if (real == run or real.startswith(run + os.sep) or real in DEVICES or "/site-packages/" in real
            or "/dist-packages/" in real or any(real.startswith(p.rstrip(os.sep) + os.sep) for p in SKIP_READ)):
        return
    if real not in READS:
        READS.append(real)

def read_allowed(path):
    try:
        real = os.path.realpath(os.fsdecode(path))
    except (TypeError, ValueError):
        return False
    return (real in ALLOW or real == run or real.startswith(run + os.sep) or real in DEVICES
            or real.startswith(SYSTEM) or "/site-packages/" in real or "/dist-packages/" in real
            or any(real.startswith(p.rstrip(os.sep) + os.sep) for p in SKIP_READ))

def save_reads():
    try:
        with open(os.path.join(run, ".champion_reads.json"), "w") as out:
            json.dump(READS, out)
    except Exception:
        pass

atexit.register(save_reads)
sys.addaudithook(hook)
sys.argv = [script]
sys.path.insert(0, run)
if prelude:
    exec(compile(prelude, "<Champion prelude>", "exec"), {"__name__": "__champion_prelude__"})
runpy.run_path(script, run_name="__main__")
"""


# ------------------------------------------------------------------ run

# CR-21 (Linux 7 Dec 2026: a PyDPF run ended with "exit code 139" and no word of a crash): a program killed
# by a signal ends with -N (no sandbox) or 128+N (bwrap reports its child's signal so).
SIGNAL_NAMES = {4: "illegal instruction", 6: "aborted", 7: "bus error", 8: "floating point exception",
                9: "killed (for example out of memory)", 11: "segmentation fault", 15: "terminated"}


def crash_note(exit_code: int | None) -> str:
    """`` (crashed: segmentation fault, signal 11)`` for an exit code that means a signal, else ``""``."""
    if exit_code is None:
        return ""
    number = -exit_code if exit_code < 0 else exit_code - 128 if exit_code > 128 else 0
    if number not in SIGNAL_NAMES:
        return ""
    return f" (crashed: {SIGNAL_NAMES[number]}, signal {number})"


# CR-23.2 (T1.5a; was T1.4j in pydyna/dpf_run.py): absolute paths written as plain strings in a script must
# be readable under the user's access level, for every script tool (the DPF server reads them outside the sandbox;
# for host-Python runs bwrap is the boundary, this check refuses before any prompt). Paths built at run time are
# not seen here (CR-23.4 input binding is the way to give inputs).
LITERAL_SKIP = ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty")


def literal_paths(text: str) -> list[str]:
    """The absolute paths written as plain strings in the script (an f-string: its fixed leading part)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    inner = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
    found = set()
    for node in ast.walk(tree):
        value = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inner:
            value = node.value
        elif isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
            value = str(node.values[0].value)
        if value and value.startswith("/") and len(value) > 1 and "\n" not in value and len(value) < 4096:
            found.add(value)
    return sorted(found)


def literal_path_findings(context: ChampionContext, text: str) -> list[Finding]:
    findings = []
    for value in literal_paths(text):
        if value in LITERAL_SKIP or value.startswith("/dev/fd/"):
            continue
        try:
            check_path(context.level, context.working_directory, value, "read")
        except PolicyDenied as exc:
            findings.append(Finding("error", 0, f"the script names {value}, which your access does not allow "
                                                f"reading: {exc}"))
    return findings


# CR-23.4 (T1.5a): inputs bound to a run. The tool call names them (name=path); trusted code resolves each with
# policy.scope.resolve_input (read right, ended grants, no link, real path, regular file, size) before any prompt,
# checks the same file again just before the run, and gives them to the script as CHAMPION_INPUTS (JSON
# {name: path}). The OS sandbox binds only granted folders, so a bound input is readable there and nothing else
# is added. The same checked script can run on a test deck and on the user's model.
INPUT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")
MAX_INPUTS = 20


def _identity(path: str) -> tuple:
    info = os.lstat(path)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def parse_inputs(values) -> dict:
    """``["model=/data/a.k", ...]`` -> ``{"model": "/data/a.k"}``; a bad entry raises PolicyDenied."""
    found = {}
    for value in values or ():
        name, sep, path = str(value).partition("=")
        if not sep or not INPUT_NAME.fullmatch(name.strip()) or not path.strip():
            raise PolicyDenied(f"input {value!r} must be name=path (name: letters, digits, _)")
        if name.strip() in found:
            raise PolicyDenied(f"input {name.strip()} is given twice")
        found[name.strip()] = path.strip()
    return found


def bind_inputs(context: ChampionContext, inputs: dict | None, limit_count: int = MAX_INPUTS) -> dict:
    from champion.policy.scope import resolve_input

    if not inputs:
        return {}
    if len(inputs) > limit_count:
        raise PolicyDenied(f"at most {limit_count} inputs")
    limit = context.config.get("files.max_model_bytes")
    bound = {}
    for name, path in inputs.items():
        if not INPUT_NAME.fullmatch(str(name)):
            raise PolicyDenied(f"input name {name!r} must be letters, digits and _")
        real = resolve_input(context.level, context.working_directory, str(path), max_bytes=limit)
        bound[name] = {"path": str(real), "identity": _identity(str(real))}
    return bound


READ_SCOPE = ("Python-level opens seen by the guard in the script's process; not seen: reads by native code "
              "and by the DPF server; the script could change this log; Champion's Python and packages left out")


def read_log(run: Path) -> dict:
    """CR-23.5: the guard's read log of a run (never claimed complete)."""
    file = run / ".champion_reads.json"
    entry = {"complete": False, "scope": READ_SCOPE, "paths": None}
    try:
        if file.is_file() and not file.is_symlink() and file.stat().st_size <= 2_000_000:
            data = json.loads(file.read_text(encoding="utf-8"))
            if isinstance(data, list) and all(isinstance(p, str) for p in data):
                entry["paths"] = data[:2000]
                return entry
        entry["note"] = "no read log (the script ended before the guard wrote it, or the log was changed)"
    except (OSError, ValueError):
        entry["note"] = "the read log could not be read"
    return entry


def read_line(reads: dict) -> str:
    paths = reads.get("paths")
    if paths is None:
        return f"files read: not known ({reads.get('note', 'no log')})"
    shown = ", ".join(Path(p).name for p in paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")
    return f"files read (Python-level log, partial): {len(paths)}{': ' + shown if paths else ''}"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read(path: Path) -> bytes:
    if not path.is_file():
        raise ToolError(f"{path} is not a file")
    size = path.stat().st_size
    if size > MAX_SCRIPT_BYTES:
        raise ToolError(f"{path.name} is {size} bytes; a script run takes at most {MAX_SCRIPT_BYTES} bytes")
    return path.read_bytes()


def preview(file: Path) -> str:
    """Line count and first lines of a written text file, as they are."""
    try:
        if file.suffix.lower() not in PREVIEW_SUFFIXES or file.stat().st_size > PREVIEW_MAX_BYTES:
            return ""
        first, count = [], 0
        with open(file, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                count += 1
                if count <= PREVIEW_LINES:
                    first.append(line.rstrip("\n")[:300])
    except OSError:
        return ""
    return f"{file.name}: {count} lines; first {len(first)}:\n" + "\n".join(first)


VERSION_CODE = ("import json, sys\nfrom importlib import metadata\nout = {}\nfor name in sys.argv[1:]:\n"
                "    try:\n        out[name] = metadata.version(name)\n    except Exception:\n"
                "        out[name] = None\nprint(json.dumps({'python': sys.version.split()[0], 'packages': out}))")
_VERSIONS: dict = {}


def package_versions(interpreter: str, names: Iterable[str], env: dict | None = None,
                     timeout: float = 30.0) -> dict:
    """CR-MC8: {"python", "packages": {name: version or None}} as the interpreter sees them with the run's
    environment (trusted fixed code, no shell); cached per interpreter, names and interpreter file time.
    A failure gives {"error": ...}, never an exception."""
    import subprocess
    names = tuple(names)
    try:
        key = (interpreter, names, os.stat(interpreter).st_mtime_ns, tuple(sorted((env or {}).items())))
    except OSError as exc:
        return {"error": f"interpreter not found: {exc}"}
    if key not in _VERSIONS:
        try:
            done = subprocess.run([interpreter, "-c", VERSION_CODE, *names], capture_output=True, text=True,
                                  timeout=timeout, env=dict(env) if env else None)
            _VERSIONS[key] = json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 else {
                "error": f"exit code {done.returncode}: {(done.stderr or '').strip()[-300:]}"}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    return _VERSIONS[key]


def _written(run: Path, script_name: str) -> list[Path]:
    skip = {script_name, *RUN_FILES}
    return [p for p in sorted(run.rglob("*")) if p.is_file() and not (p.parent == run and p.name in skip)]


@dataclass
class ScriptRun:
    tool: str
    backend: ExecutionBackend
    extra_checks: tuple[Callable[[str], list[Finding]], ...] = ()
    runs_folder: str | None = None
    note: str = ""
    reviewer: Any = None  # M3b: callable(context, request_text, script_text, findings) -> Verdict
    details: dict = field(default_factory=dict)
    # M3e.5 (DPF runs on M3): note may also be callable(context) -> str (shown in the prompt; raising
    # ToolError refuses before the reviewer); prepare(context) -> Prepared after the approval (for example
    # obtain the DPF server); prelude: Champion's code run under the guard before the script; limits(context).
    prepare: Any = None
    prelude: str = ""
    prelude_label: str = ""
    limits: Any = None
    review_notes: Any = ""  # m3b-2: str or callable(context, script_text) -> str: Champion's facts for the reviewer
    # CR-23.6: after_run(context, run_folder, record) -> (ok, lines), called after a passed run (for example the
    # result.json contract); not ok -> the run is FAILED
    after_run: Any = None
    # CR-MC7 (T1.5a-MC, 9 Dec 2026): after_failure(context, run_folder, record) -> lines, called after a run
    # that did not pass (exit code, time limit), e.g. to record the failure as evidence. It never changes the
    # outcome; an exception in it is reported as one line.
    after_failure: Any = None
    # CR-MC8 (T1.5a-MC, 10 Dec 2026): installed packages whose versions are kept in run.json "environment"
    # (asked from the run's interpreter after the run; API evidence for later learning). Empty: not asked.
    package_versions: tuple = ()
    reads_only_inputs: bool = False  # CR-23.9: the guard refuses reads outside the bound inputs (and system files)
    # T1.5a-M0.3 (shared part): expand_inputs(context, inputs) -> (inputs, run_files {name: text}, lines): trusted
    # code that adds inputs (for example a deck's include files), files Champion writes into the run folder before
    # the run, and Champion's own result lines; PolicyDenied refuses the run before any prompt. T1.5a-MC3: it may
    # return a fourth item, facts (a JSON-able dict, e.g. the model identity), kept in run.json "input_facts" and
    # given to after_run in the record (trusted: written by Champion, not by the script)
    expand_inputs: Any = None
    max_inputs: int = 20


@dataclass
class Prepared:
    """M3e.5: what ``ScriptRun.prepare`` gives the run: environment, result lines, and ``finish`` (always called)."""
    env: dict = field(default_factory=dict)
    lines: tuple = ()
    finish: Any = None


def runs_root(context: ChampionContext, runs_folder: str | None = None) -> Path:
    name = runs_folder or context.config.get("execution.scripts.runs_folder") or "champion_runs"
    if os.path.isabs(name) or ".." in Path(name).parts:
        raise ToolError("execution.scripts.runs_folder must be a folder name inside the working folder")
    return check_path(context.level, context.working_directory, name, "edit")


def run_script(context: ChampionContext, path: str, spec: ScriptRun, audit: dict | None = None,
               inputs: dict | None = None) -> str:
    audit = audit if audit is not None else {}
    if not context.level.allows("edit"):
        raise PolicyDenied(f"access level {context.level.name} does not allow script runs (they run code and "
                           "write a run folder); a folder with edit access is needed")
    backend = spec.backend
    file = check_path(context.level, context.working_directory, path, "read")
    if file.suffix.lower() not in backend.suffixes:
        raise ToolError(f"{file.name}: {backend.name} runs {', '.join(backend.suffixes)} files only")
    data = _read(file)
    digest = _sha(data)
    # CR-24.9: remember the already-readable task script even if approval is declined.
    # This is a reuse hint, never authorization; every later run rechecks everything.
    context.task_script = {"path": str(file), "sha256": digest}
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ToolError(f"{file.name} is not UTF-8 (byte {exc.start})") from None
    findings = python_findings(text, backend.allow_network)
    findings += literal_path_findings(context, text)  # CR-23.2: every script tool
    for check in spec.extra_checks:
        findings += list(check(text))
    audit.update({"path": str(file), "sha256": digest, "backend": backend.name,
                  "findings": [str(f) for f in findings][:20]})
    run_files, champion_lines, input_facts = {}, [], None
    try:
        if spec.expand_inputs is not None:  # T1.5a-M0.3
            inputs, run_files, champion_lines, *more = spec.expand_inputs(context, dict(inputs or {}))
            input_facts = more[0] if more else None  # T1.5a-MC3
        bound = bind_inputs(context, inputs, spec.max_inputs)  # CR-23.4: before any prompt or run folder
    except PolicyDenied as exc:
        return f"Not run: an input of {file.name} is not allowed: {exc}. Nothing was run."
    if bound:
        audit["inputs"] = {n: b["path"] for n, b in bound.items()}
    cap = context.config.get("execution.scripts.max_runs_per_task") or 3
    done = getattr(context, "task_runs", None)
    if done is not None and len(done) >= cap:  # CR-23.6: before any prompt
        audit["run_limit"] = {"runs": len(done), "limit": cap}
        return (f"Not run: this task has already run {len(done)} script(s), the limit per user request "
                f"(execution.scripts.max_runs_per_task: {cap} = 1 run + {cap - 1} repairs). Nothing was run. Stop "
                "repairing; report the last failure, where its run.log is, and the next step to the user.")
    errors = [f for f in findings if f.level == "error"]
    if errors:
        return "\n".join([f"Not run: the static check found {len(errors)} error(s) in {file.name} "
                          f"(SHA-256 {digest[:16]}...); fix them and ask again. Nothing was run.",
                          *map(str, findings)])
    note = spec.note(context) if callable(spec.note) else spec.note  # M3e.5: may refuse (ToolError)
    root = runs_root(context, spec.runs_folder)
    stem = NAME.sub("_", file.stem)[:40] or "script"
    run = root / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-{stem}-{digest[:8]}"
    number = 2
    while os.path.lexists(run):  # the same script twice in one second: a new folder each time
        run = run.with_name(f"{run.name.rsplit('~', 1)[0]}~{number}")
        number += 1
    env = {n: os.environ[n] for n in backend.env_names if n in os.environ}
    env["TMPDIR"] = str(run / "tmp")
    env["PYTHONUNBUFFERED"] = "1"  # CR-21: output printed before a crash is kept (Linux 7 Dec 2026: lost)
    if bound:  # CR-23.4 (fixed by Champion; config cannot pass this name)
        env["CHAMPION_INPUTS"] = json.dumps({n: b["path"] for n, b in bound.items()})
    if spec.reads_only_inputs:  # CR-23.9
        env["CHAMPION_READ_ALLOW"] = json.dumps([b["path"] for b in bound.values()])
    box = None
    if context.config.get("execution.scripts.sandbox") == "bwrap":  # M3e: fail closed before any model or prompt
        from champion.execution import sandbox

        try:
            box = sandbox.plan(context, backend.interpreter, str(run), env, network=backend.allow_network)
        except sandbox.SandboxError as exc:
            return (f"Not run: {file.name} would run in the OS sandbox (execution.scripts.sandbox: bwrap), but {exc}. "
                    "Nothing was run. Fix bwrap, or set execution.scripts.sandbox: none to run without an OS "
                    "sandbox (the approval prompt then says so).")
        audit["sandbox"] = {"read": list(box.read), "write": list(box.write), "network": box.network}
    review = None
    if spec.reviewer is not None:  # M3b
        notes = spec.review_notes(context, text) if callable(spec.review_notes) else spec.review_notes
        extra = {"notes": notes} if notes else {}
        from champion.core.requests import request_words

        # CR-24.2: a refusal holds for this script and task for the whole session; a "yes" does not change it
        refusals = getattr(context, "review_refusals", None)
        refusal_key = (f"{spec.tool}|{digest}|{getattr(context, 'task_request', '') or context.user_request}|"
                       f"{notes or ''}")  # Champion's own facts (M3b.1) change the basis, a "yes" does not
        if refusals is not None and refusal_key in refusals:
            return "\n".join([f"Not run: the script reviewer refused {file.name} (SHA-256 {digest[:16]}...) for this "
                              "request earlier in this session. A confirmation does not override a reviewer "
                              "refusal. Nothing was run. Change the script, or make a new request.",
                              *[f"- {r}" for r in refusals[refusal_key]]])
        review = spec.reviewer(context, request_words(context), text, findings, digest, **extra)
        audit["review"] = review.as_dict()
        if review.decision != "allow":
            failed = review.reasons and review.reasons[0].startswith(("the script reviewer could not be asked",
                                                                     "the reviewer's answer was not"))
            if refusals is not None and not failed:  # a failed review call is not a verdict to keep
                refusals[refusal_key] = list(review.reasons)
            return "\n".join([f"Not run: the script reviewer refused {file.name} (SHA-256 {digest[:16]}...). "
                              "Nothing was run.", *[f"- {r}" for r in review.reasons]])
    warnings = [f for f in findings if f.level == "warning"]
    summary = f"static check: {len(warnings)} warning(s)" if warnings else "static check: clean"
    if review is not None:
        summary += (f"; reviewer{' (earlier review of this code and request)' if review.reused else ''}: "
                    f"allow ({'; '.join(review.reasons)[:300]})")
    label = f"<Champion guard, {spec.prelude_label}, then the script>" if spec.prelude else "<Champion guard, then the script>"
    argv = (backend.interpreter, "-c", label, str(run / file.name))
    from champion.execution.run_policy import decide  # CR-23.3

    decision = decide(context.config, tool=spec.tool, network=backend.allow_network, sandbox=box,
                      findings=findings, review=review)
    audit["authorization"] = decision.as_dict()
    inputs_text = ", ".join(f"{n}={b['path']}" for n, b in bound.items())
    if not decision.auto:
        ask(context, ApprovalRequest(spec.tool, backend.interpreter, argv, "check", str(run), context.level.name,
                                     (str(file), str(run), *(b["path"] for b in bound.values())),
                                     note=f"runs {file.name} (SHA-256 {digest[:16]}...) with {backend.describe()} in a "
                                          f"new run folder; it may write only there; "
                                          f"{box.describe() if box else 'NO OS sandbox (execution.scripts.sandbox: none)'}; "
                                          f"{summary}"
                                          f"{'; ' + note if note else ''}"
                                          f"{'; inputs (read-only): ' + inputs_text if bound else ''}"))
    again = _read(file)
    if _sha(again) != digest:
        raise ToolError(f"not run: {file.name} changed after the check and approval; ask again")
    for name, entry in bound.items():  # CR-23.4: the same file as checked (no swap after the check)
        if _identity(entry["path"]) != entry["identity"]:
            raise ToolError(f"not run: input {name} ({entry['path']}) changed after the check; ask again")
    if done is not None:
        done.append(f"{spec.tool}:{digest[:16]}")  # CR-23.6: counted when it really runs
    folders = getattr(context, "turn_run_folders", None)
    if folders is not None:  # CR-24.11: the run folders of this turn, for the answer record
        folders.append(run.name)
    (run / "tmp").mkdir(parents=True)
    script = run / file.name
    script.write_bytes(data)
    for name, content in run_files.items():  # T1.5a-M0.3: Champion's own files for the run (e.g. model_files.json)
        if "/" in name or name in (file.name, *RUN_FILES) or not name.strip(". "):
            raise ToolError(f"internal: bad run file name {name!r}")
        (run / name).write_text(content, encoding="utf-8")
    limits = spec.limits(context) if spec.limits is not None else Limits.from_config(context.config)
    try:
        prepared = spec.prepare(context) if spec.prepare is not None else Prepared()  # M3e.5
    except BaseException:
        shutil.rmtree(run, ignore_errors=True)  # nothing ran: no run folder is left
        raise
    for name, value in prepared.env.items():
        env.setdefault(name, value)
    audit.update({"run_folder": str(run), "env": sorted(env)})
    started = time.time()
    inner = [backend.interpreter, "-c", GUARD, str(run), str(script), "1" if backend.allow_network else "0"]
    if spec.prelude:
        inner.append(spec.prelude)
    try:
        if box is not None:  # M3e
            result = run_steps([box.argv(inner, str(run))], str(run), limits, env, executables=[box.program],
                               home=str(run / "tmp"))
        else:
            result = run_steps([inner], str(run), limits, env, executables=[backend.interpreter],
                               home=str(run / "tmp"))  # HOME = TMPDIR = run/tmp, as in the sandbox
    finally:
        if prepared.finish is not None:
            prepared.finish()  # M3e.5: for example the DPF server lease ends
    # Linux 4 Dec 2026: matplotlib built its font cache in HOME (run/tmp) and it was listed and previewed as a
    # result. tmp is the run's HOME and TMPDIR scratch space, not a result: it is removed after the run.
    shutil.rmtree(run / "tmp", ignore_errors=True)
    written = [p for p in _written(run, file.name) if not (p.parent == run and p.name in run_files)]
    reads = read_log(run)  # CR-23.5
    (run / "run.log").write_text((result.stdout or "") + ("\n[stderr]\n" + result.stderr if result.stderr else ""),
                                 encoding="utf-8")
    passed = result.exit_code == 0 and not result.timed_out
    record = {"tool": spec.tool, "script": str(file), "sha256": digest, "backend": backend.name,
              "interpreter": backend.interpreter, "run_folder": str(run), "exit_code": result.exit_code,
              "crash": crash_note(result.exit_code).strip(" ()") or None,  # CR-21
              "authorization": audit.get("authorization"),  # CR-23.3
              "read_files": reads,  # CR-23.5
              "inputs": {n: {"path": b["path"], "size": b["identity"][2]} for n, b in bound.items()},  # CR-23.4
              "timed_out": result.timed_out, "seconds": round(result.seconds, 2), "started": started,
              "passed": passed, "findings": [str(f) for f in findings],
              "review": review.as_dict() if review is not None else None,
              "sandbox": box.as_dict() if box is not None else None,  # M3e
              "files": [str(p.relative_to(run)) for p in written],
              "champion_lines": champion_lines}
    if input_facts is not None:
        record["input_facts"] = input_facts  # T1.5a-MC3
    if spec.package_versions:  # CR-MC8
        record["environment"] = package_versions(backend.interpreter, spec.package_versions, env)
    after = []
    if passed and spec.after_run is not None:  # CR-23.6
        try:
            ok, after = spec.after_run(context, run, record)
        except Exception as exc:  # noqa: BLE001 - fail closed: an after-run check that breaks fails the run
            ok, after = False, [f"the after-run check failed: {type(exc).__name__}: {str(exc)[:200]}"]
        after = list(after)
        record["after_run"] = {"ok": bool(ok), "lines": after[:50]}
        if not ok:
            passed = record["passed"] = False
    elif not passed and spec.after_failure is not None:  # CR-MC7
        try:
            after = list(spec.after_failure(context, run, record) or [])[:10]
        except Exception as exc:  # noqa: BLE001 - recording a failure never changes the outcome
            after = [f"the after-failure step failed: {type(exc).__name__}: {str(exc)[:200]}"]
    (run / "run.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    number = _record_change(context, spec.tool, run, result.exit_code, len(written))  # M3c
    audit.update({"exit_code": result.exit_code, "timed_out": result.timed_out, "files": record["files"][:20]})
    lines = [f"Ran {file.name} (SHA-256 {digest[:16]}...) with {backend.describe()} in {run}",
             *prepared.lines, decision.line(), read_line(reads),
             f"exit code {result.exit_code}{crash_note(result.exit_code)}, {result.seconds:.1f} s"]
    if result.stdout:
        lines.append(result.stdout.rstrip("\n"))
    if result.stderr:
        lines += ["[stderr]", result.stderr.rstrip("\n")]
    if result.truncated:
        lines.append(f"[output cut: first {limits.output_chars} characters shown; all of it in run.log]")
    if result.timed_out:
        lines.append(f"[stopped at the time limit of {limits.timeout_seconds:.0f} s]")
    if result.redacted:
        lines.append("[private keys or tokens in the output were hidden by Champion]")
    if warnings:
        lines += ["Static check warnings:", *map(str, warnings)]
    lines.append("Files written in the run folder: " +
                 (", ".join(str(p.relative_to(run)) for p in written[:MAX_LISTED]) or "none") +
                 (f" ... and {len(written) - MAX_LISTED} more" if len(written) > MAX_LISTED else ""))
    lines += [shown for shown in (preview(p) for p in written[:MAX_LISTED]) if shown]
    lines += after
    lines += champion_lines  # T1.5a-M0.3: from Champion's code, not from the script
    if done is not None:
        lines.append(f"Script runs in this task: {len(done)} of {cap}")
    lines.append(f"Run: {'PASSED' if passed else 'FAILED'} (run.log and run.json in the run folder)")
    if number:
        lines.append(f"Change #{number}: the run folder; /undo removes it while its files are unchanged")
    return "\n".join(lines)


def _record_change(context: ChampionContext, tool: str, run: Path, exit_code: int, count: int) -> int:
    """M3c: the run folder is one change-list entry; /undo removes it while its files are unchanged."""
    from champion.tools import changes

    files = {str(p.relative_to(run)): _sha(p.read_bytes()) for p in sorted(run.rglob("*")) if p.is_file()}
    return changes.record(context, tool=tool, action="created", path=run,
                          detail=f"run folder, {count} file(s) written by the script, exit code {exit_code}",
                          undo={"kind": "run_folder", "path": str(run), "files": files})


# ------------------------------------------------------------------ tools

def make_script_tool(name: str, backend: Callable[[ChampionContext], ExecutionBackend], description: str,
                     extra_checks: Iterable[Callable[[str], list[Finding]]] = (), note: str = "",
                     reviewer: Callable[[ChampionContext], Any] | None = None, with_inputs: bool = False,
                     spec_options: dict | None = None):
    """A tool ``name(path)`` for an agent (tracks); right ``edit``; approval as the run policy decides (CR-23.3).
    CR-23.4: ``with_inputs`` adds ``inputs`` (a list of name=path) bound to the run."""
    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.tools.guard import requires, run_guarded

    if not has_rule(name):
        register(ToolRule(name, "edit", description.split(".")[0][:120], approval="always"))
    checks = tuple(extra_checks)

    def run(ctx, path: str, inputs) -> Any:
        audit: dict = {"path": path}
        if inputs:
            audit["requested_inputs"] = list(inputs)  # CR-24.4: part of what makes two calls the same

        def action() -> str:
            spec = ScriptRun(name, backend(ctx.context), checks, note=note,
                             reviewer=reviewer(ctx.context) if reviewer is not None else None,
                             **(spec_options or {}))
            try:
                given = parse_inputs(inputs)
            except PolicyDenied as exc:
                return f"Not run: {exc}. Nothing was run."
            return run_script(ctx.context, path, spec, audit, inputs=given)

        return run_guarded(ctx, name, audit, action)

    if with_inputs:
        async def tool(ctx: RunContextWrapper[ChampionContext], path: str, inputs: list[str] | None = None) -> str:
            return await run(ctx, path, inputs)

        tool.__doc__ = f"""{description}

    Args:
        path: The saved script; relative paths start at the working folder.
        inputs: Input files for the script as name=path (for example model=/data/car.k); the script reads them
            from the CHAMPION_INPUTS environment variable (JSON name -> path). Each must be readable for the user.
    """
    else:
        async def tool(ctx: RunContextWrapper[ChampionContext], path: str) -> str:
            return await run(ctx, path, None)

        tool.__doc__ = f"""{description}

    Args:
        path: The saved script; relative paths start at the working folder.
    """
    tool.__name__ = name
    return function_tool(tool, name_override=name, is_enabled=requires("edit"))


def default_reviewer(context: ChampionContext):
    """M3b: the reviewer when execution.scripts.review is true (tracks pass this to make_script_tool)."""
    if not context.config.get("execution.scripts.review"):
        return None
    from champion.execution.review import model_reviewer  # M3b
    return model_reviewer(context)


run_python_script = make_script_tool(
    "run_python_script", lambda context: host_python(context),
    "Run a saved Python script (M3): Champion checks it, the user approves every run, and it runs in a new "
    "run folder in the working folder, where it may write; the result lists the files it wrote. Use it when "
    "the user asks to run a script that is saved in the working folder.",
    reviewer=default_reviewer)
