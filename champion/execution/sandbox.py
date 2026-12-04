"""M3e: an OS sandbox for script runs with bubblewrap (``bwrap``).

Linux lh5108px 3 Dec 2026: /usr/bin/bwrap 0.4.0 (not setuid), user namespaces on, kernel 4.18 (no Landlock);
probes: a write outside a bound folder fails (read-only), no network with --unshare-net, the venv Python
imports ansys.dyna.core in a root that holds only the allowed folders ($HOME and /nobackup not there).

The script runs in a new root with ONLY these folders, read-only: /usr, /etc (and /bin, /sbin, /lib,
/lib64 as on the host), the interpreter's own folders (prefixes, sys.path, symlink chain), the
LD_LIBRARY_PATH folders, the working folder and the folders the access level grants (all of / read-only
when the access level reads outside); the run folder is the only writable one, bound on top. New user,
pid, ipc, uts and cgroup namespaces, no network unless the backend needs it, a new session, the child
dies with Champion. Only bwrap 0.4.0 options are used (no --clearenv: the environment is already clean).
The M3a guard and static check stay as extra layers. Not covered: reads inside the allowed folders,
CPU/memory beyond the rlimits (no cgroups).
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass

SYSTEM = ("/usr", "/etc")
LINKS = ("/bin", "/sbin", "/lib", "/lib64")
PROBE_SECONDS = 30
_FOLDERS = """import json, sys
print(json.dumps([sys.prefix, sys.base_prefix, sys.exec_prefix, getattr(sys, "base_exec_prefix", ""), *sys.path]))"""


class SandboxError(Exception):
    """bwrap is configured but cannot be used; the run is refused (fail closed)."""


@dataclass(frozen=True)
class Sandbox:
    program: str
    read: tuple[str, ...]
    write: tuple[str, ...]
    network: bool
    home: str

    def argv(self, inner: list[str], cwd: str) -> list[str]:
        args = [self.program, "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
                "--unshare-cgroup-try", "--die-with-parent", "--new-session"]
        if not self.network:
            args.append("--unshare-net")
        if "/" in self.read:
            args += ["--ro-bind", "/", "/"]
        else:
            for link in LINKS:
                if os.path.islink(link):
                    args += ["--symlink", os.readlink(link), link]
                elif os.path.isdir(link):
                    args += ["--ro-bind", link, link]
        args += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
        for folder in self.read:
            if folder != "/":
                args += ["--ro-bind", folder, folder]
        for folder in self.write:
            args += ["--bind", folder, folder]
        args += ["--setenv", "HOME", self.home, "--chdir", cwd]
        return args + list(inner)

    def describe(self) -> str:
        net = "network allowed" if self.network else "no network"
        return (f"OS sandbox bwrap ({net}; read-only: {len(self.read)} folder(s); writable: the run folder only)")

    def as_dict(self) -> dict:
        return asdict(self)


def program(config) -> str:
    """The bwrap to use: execution.scripts.bwrap, else bwrap on PATH ('' when there is none)."""
    configured = config.get("execution.scripts.bwrap")
    return configured or shutil.which("bwrap") or ""


@functools.lru_cache(maxsize=8)
def probe(bwrap: str) -> str:
    """'' when bwrap starts a sandbox here, else why not (cached per program)."""
    if not bwrap or not os.path.isabs(bwrap) or not os.access(bwrap, os.X_OK):
        return f"bwrap not found ({bwrap or 'not on PATH'}; set execution.scripts.bwrap to its absolute path)"
    try:
        done = subprocess.run([bwrap, "--unshare-user", "--unshare-pid", "--unshare-net", "--die-with-parent",
                               "--ro-bind", "/", "/", "--proc", "/proc", "--dev", "/dev", "true"],
                              capture_output=True, text=True, timeout=PROBE_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"{bwrap} could not be started ({type(exc).__name__}: {exc})"
    if done.returncode != 0:
        return f"{bwrap} cannot make a sandbox here (exit {done.returncode}): {(done.stderr or done.stdout).strip()[:300]}"
    return ""


def _chain(path: str) -> list[str]:
    """``path`` and every symlink hop to its target (absolute)."""
    hops, seen = [path], set()
    while os.path.islink(hops[-1]) and hops[-1] not in seen and len(hops) < 40:
        seen.add(hops[-1])
        target = os.readlink(hops[-1])
        hops.append(os.path.normpath(os.path.join(os.path.dirname(hops[-1]), target)))
    return hops


@functools.lru_cache(maxsize=16)
def interpreter_folders(python: str, library_path: str = "") -> tuple[str, ...]:
    """The folders ``python`` needs: what it reports (prefixes, sys.path) and its symlink chain."""
    folders = []
    for hop in _chain(python):
        folders.append(os.path.dirname(os.path.dirname(hop)))  # .../bin/python -> ...
    env = {"PATH": "/usr/bin:/bin"}
    if library_path:
        env["LD_LIBRARY_PATH"] = library_path
    try:
        done = subprocess.run([python, "-c", _FOLDERS], capture_output=True, text=True, timeout=PROBE_SECONDS,
                              env=env, stdin=subprocess.DEVNULL)
        folders += [p for p in json.loads(done.stdout) if isinstance(p, str)]
    except (OSError, subprocess.SubprocessError, ValueError):
        pass  # the run itself then reports what is missing
    return tuple(folders)


def minimal(paths) -> tuple[str, ...]:
    """Existing absolute folders (each as given and as its real path), without those inside another."""
    found = set()
    for path in paths:
        if not path or not os.path.isabs(path):
            continue
        for form in {os.path.normpath(path), os.path.realpath(path)}:
            if os.path.isdir(form):
                found.add(form)
            elif os.path.isfile(form):
                found.add(os.path.dirname(form))
    ordered = sorted(found, key=lambda p: (p.count(os.sep), p))
    kept: list[str] = []
    for path in ordered:
        if not any(path == k or path.startswith(k.rstrip(os.sep) + os.sep) for k in kept):
            kept.append(path)
    return tuple(sorted(kept))


def plan(context, interpreter: str, run: str, env: dict, network: bool = False) -> Sandbox:
    """The sandbox of one run, or SandboxError when bwrap is configured but cannot be used."""
    bwrap = program(context.config)
    problem = probe(bwrap)
    if problem:
        raise SandboxError(problem)
    level = context.level
    if getattr(level, "outside", "none") != "none":
        read = ("/",)
    else:
        granted = [str(f.path) for f in getattr(level, "folders", ()) if getattr(f, "right", "none") != "none"]
        library = [p for p in env.get("LD_LIBRARY_PATH", "").split(os.pathsep) if p]
        read = minimal([*SYSTEM, *interpreter_folders(interpreter, env.get("LD_LIBRARY_PATH", "")), *library,
                        str(context.working_directory), *granted])
    # the run folder is made after the approval: both its forms are bound writable (the script and cwd use the
    # given form, the guard the real path); bwrap needs them to exist when the run starts, and they do
    write = tuple(sorted({os.path.normpath(run), os.path.realpath(run)}))
    return Sandbox(bwrap, read, write, network, os.path.join(os.path.realpath(run), "tmp"))
