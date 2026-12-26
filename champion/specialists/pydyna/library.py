"""T1.5a-F (step 14): the PyDyna script library - script versions, their evidence records, acceptance, reuse.

* Store: ``pydyna.library_folder`` (default ``~/.champion/pydyna/library``). The folder must have a ``.champion``
  component: every agent file tool refuses such paths (policy/sensitive.py), and it may not lie inside the
  working folder (a sandboxed run can read the working folder). Mode 0700, files 0600, symbolic links refused.
  Only this module writes it; agents read it through ``library_search`` (read-only).
* One entry per script version (script id = file stem, SHA-256 of the code): the code itself
  (``entries/<id>/<sha>.py``) and its metadata (``entries/<id>/<sha>.json``: requirement, tool, interpreter,
  dependencies, inputs, result contract, created) with records kept apart by kind:
  ``execution`` (run folder, passed, result schema, model fingerprint, static findings),
  ``test`` (a trial run on a Champion test deck, compared with its manifest),
  ``verification`` (method level on reference decks, or model level: method, evidence, provenance,
  tolerance, outcome), ``acceptance`` (who, when - only /accept by an acceptor at the terminal).
* Integrity: every entry carries an HMAC (key ``.key`` in the store, 0600); the stored code must match its SHA.
  A changed entry or code is reported as TAMPERED and never reused or accepted.
* States (decision 3): GENERATED, STATIC_CHECKED, TESTED, EXECUTION_PASSED, ENGINEERING_VERIFIED, ACCEPTED.
  ENGINEERING_VERIFIED only from a verification record with evidence (reference values with provenance and
  tolerance) written by Champion's code - never by a script or an agent; generated test decks never verify.
  ACCEPTED is the user's decision for that exact SHA and never means correctness; another SHA is a new
  version, not accepted.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

from agents import RunContextWrapper

from champion.policy.scope import find_symlink

LIBRARY_VERSION = 1
STATES = ("GENERATED", "STATIC_CHECKED", "TESTED", "EXECUTION_PASSED", "ENGINEERING_VERIFIED", "ACCEPTED")
KINDS = ("execution", "test", "verification", "acceptance")
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
MAX_RECORDS = 200  # per kind and version; the oldest go first (acceptance and verification are kept)
TRACKED_PACKAGES = ("ansys-dyna-core", "ansys-dpf-core", "ansys-dpf-post", "numpy")


class LibraryError(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_folder() -> Path:
    return Path.home() / ".champion" / "pydyna" / "library"


def folder_problem(root: Path, working: Path | None = None) -> str | None:
    root = Path(os.path.abspath(root))
    if ".champion" not in root.parts:
        return f"{root} has no .champion folder in its path (agent file tools must never reach the library)"
    if working is not None:
        work = os.path.realpath(working)
        real = os.path.realpath(root)
        if real == work or real.startswith(work.rstrip(os.sep) + os.sep):
            return f"{root} is inside the working folder {working} (sandboxed runs can read it)"
    link = find_symlink(root)
    if link is not None:
        return f"{link} is a symbolic link"
    return None


def installed_versions(names=TRACKED_PACKAGES) -> dict:
    from importlib import metadata

    found = {"python": ".".join(map(str, sys.version_info[:3]))}
    for name in names:
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            found[name] = None
    return found


def dependencies_for(code: str) -> dict:
    """The tracked packages a script imports, with Champion's installed versions (the run uses host Python)."""
    wanted = [n for n, mod in (("ansys-dyna-core", "ansys.dyna"), ("ansys-dpf-core", "ansys.dpf.core"),
                               ("ansys-dpf-post", "ansys.dpf.post"), ("numpy", "numpy"))
              if re.search(rf"^\s*(import|from)\s+{re.escape(mod)}\b", code, re.M)]
    versions = installed_versions(wanted)
    return {k: v for k, v in versions.items() if k == "python" or k in wanted}


class Library:
    def __init__(self, root: Path, *, working: Path | None = None):
        self.root = Path(os.path.abspath(root))
        problem = folder_problem(self.root, working)
        if problem:
            raise LibraryError(problem)

    # ------------------------------------------------------------------ storage
    def _ready(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        if find_symlink(self.root) is not None:
            raise LibraryError(f"{self.root}: symbolic link in the path")

    def _key(self) -> bytes:
        self._ready()
        path = self.root / ".key"
        if path.is_symlink():
            raise LibraryError("the library key is a symbolic link")
        if not path.exists():
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(secrets.token_bytes(32))
            except FileExistsError:
                pass
        return path.read_bytes()

    def _mac(self, data: dict) -> str:
        body = json.dumps({k: v for k, v in data.items() if k != "mac"}, sort_keys=True, ensure_ascii=False)
        return hmac.new(self._key(), body.encode("utf-8"), hashlib.sha256).hexdigest()

    def _dir(self, script_id: str) -> Path:
        if not ID_RE.match(script_id or ""):
            raise LibraryError(f"bad script id {script_id!r} (letters, digits, _ . -)")
        return self.root / "entries" / script_id

    def _write(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.is_symlink() or find_symlink(path.parent) is not None:
            raise LibraryError(f"{path}: symbolic link refused")
        tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)

    def _save(self, entry: dict) -> None:
        entry["mac"] = self._mac(entry)
        path = self._dir(entry["script_id"]) / f"{entry['sha256']}.json"
        self._write(path, json.dumps(entry, indent=1, ensure_ascii=False).encode("utf-8"))

    # ------------------------------------------------------------------ reading
    def load(self, script_id: str, sha: str) -> dict:
        if not SHA_RE.match(sha or ""):
            raise LibraryError(f"bad SHA-256 {sha!r}")
        folder = self._dir(script_id)
        meta, code = folder / f"{sha}.json", folder / f"{sha}.py"
        for path in (meta, code):
            if path.is_symlink():
                raise LibraryError(f"TAMPERED: {path.name} is a symbolic link")
            if not path.is_file():
                raise LibraryError(f"no library entry {script_id} {sha[:8]}")
        try:
            entry = json.loads(meta.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise LibraryError(f"TAMPERED: {meta.name} is not JSON ({exc})") from None
        if not isinstance(entry, dict) or not hmac.compare_digest(str(entry.get("mac", "")), self._mac(entry)):
            raise LibraryError(f"TAMPERED: the metadata of {script_id} {sha[:8]} changed outside Champion")
        if hashlib.sha256(code.read_bytes()).hexdigest() != sha or entry.get("sha256") != sha:
            raise LibraryError(f"TAMPERED: the stored code of {script_id} {sha[:8]} does not match its SHA-256")
        return entry

    def code(self, script_id: str, sha: str) -> str:
        self.load(script_id, sha)
        return (self._dir(script_id) / f"{sha}.py").read_text(encoding="utf-8")

    def versions(self, script_id: str) -> list[tuple[str, dict | None, str]]:
        """(sha, entry or None, problem) for every stored version, oldest first."""
        folder = self._dir(script_id)
        found = []
        for meta in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            sha = meta.stem
            try:
                found.append((sha, self.load(script_id, sha), ""))
            except LibraryError as exc:
                found.append((sha, None, str(exc)))
        return sorted(found, key=lambda item: (item[1] or {}).get("created", ""))

    def script_ids(self) -> list[str]:
        base = self.root / "entries"
        return sorted(p.name for p in base.iterdir() if p.is_dir() and ID_RE.match(p.name)) if base.is_dir() else []

    def find(self, script_id: str, prefix: str) -> dict:
        prefix = (prefix or "").lower()
        if not re.fullmatch(r"[0-9a-f]{8,64}", prefix):
            raise LibraryError("give at least the first 8 hex digits of the SHA-256")
        hits = [(sha, entry, problem) for sha, entry, problem in self.versions(script_id) if sha.startswith(prefix)]
        if not hits:
            raise LibraryError(f"no library entry {script_id} {prefix}")
        if len(hits) > 1:
            raise LibraryError(f"{prefix} matches {len(hits)} versions of {script_id}; give more digits")
        if hits[0][1] is None:
            raise LibraryError(hits[0][2])
        return hits[0][1]

    # ------------------------------------------------------------------ writing (trusted code only)
    def register(self, script_id: str, code: str, meta: dict) -> dict:
        sha = hashlib.sha256(code.encode("utf-8")).hexdigest()
        folder = self._dir(script_id)
        if (folder / f"{sha}.json").exists():
            return self.load(script_id, sha)
        self._ready()
        self._write(folder / f"{sha}.py", code.encode("utf-8"))
        created = datetime.now(timezone.utc).isoformat(timespec="microseconds")  # orders versions
        entry = {"library_version": LIBRARY_VERSION, "script_id": script_id, "sha256": sha, "created": created,
                 **{k: v for k, v in meta.items() if k not in ("script_id", "sha256", "mac", "records")},
                 "records": {kind: [] for kind in KINDS}}
        self._save(entry)
        return entry

    def add(self, script_id: str, sha: str, kind: str, data: dict) -> dict:
        if kind not in KINDS:
            raise LibraryError(f"unknown record kind {kind!r}")
        entry = self.load(script_id, sha)
        records = entry.setdefault("records", {}).setdefault(kind, [])
        records.append({"at": now(), **data})
        if kind in ("execution", "test") and len(records) > MAX_RECORDS:
            del records[:len(records) - MAX_RECORDS]
        self._save(entry)
        return entry


# ---------------------------------------------------------------------- states and text
def states(entry: dict) -> list[str]:
    records = entry.get("records") or {}
    found = ["GENERATED"]
    executions = records.get("execution") or []
    if executions:
        found.append("STATIC_CHECKED")  # a run happens only after the static check found no error
    if any(r.get("outcome") == "passed" for r in records.get("test") or []):
        found.append("TESTED")
    if any(r.get("passed") and r.get("result_schema") == "valid" for r in executions):
        found.append("EXECUTION_PASSED")
    if any(verified(r) for r in records.get("verification") or []):
        found.append("ENGINEERING_VERIFIED")
    if records.get("acceptance"):
        found.append("ACCEPTED")
    return found


def verified(record: dict) -> bool:
    """A verification record counts only with evidence: reference values with provenance and tolerance."""
    evidence = record.get("evidence") or {}
    return (record.get("outcome") == "verified" and record.get("recorded_by") == "champion"
            and bool(evidence.get("provenance")) and evidence.get("tolerance") is not None
            and evidence.get("source") != "generated")


def short(entry: dict) -> str:
    return f"{entry['script_id']} {entry['sha256'][:8]}"


def status_line(entry: dict) -> str:
    s = states(entry)
    acceptance = (entry.get("records") or {}).get("acceptance") or []
    accepted = (f"ACCEPTED by {acceptance[-1].get('by')} {acceptance[-1].get('at', '')[:10]}" if acceptance
                else f"NOT ACCEPTED (/accept {entry['script_id']} {entry['sha256'][:8]})")
    verified_text = "ENGINEERING VERIFIED" if "ENGINEERING_VERIFIED" in s else "engineering NOT VERIFIED"
    return f"{short(entry)}: {', '.join(x for x in s if x not in ('ACCEPTED', 'ENGINEERING_VERIFIED'))}; " \
           f"{verified_text}; {accepted}"


def describe_entry(entry: dict) -> list[str]:
    r = entry.get("records") or {}
    lines = [status_line(entry),
             f"  requirement: {str(entry.get('requirement', ''))[:300]}",
             f"  tool: {entry.get('tool')}; created {entry.get('created')}; contract {entry.get('contract')}",
             f"  dependencies: {json.dumps(entry.get('dependencies') or {}, sort_keys=True)}",
             f"  records: {len(r.get('execution') or [])} execution(s), {len(r.get('test') or [])} test(s), "
             f"{len(r.get('verification') or [])} verification(s), {len(r.get('acceptance') or [])} acceptance(s)"]
    for v in (r.get("verification") or [])[-3:]:
        lines.append(f"  verification ({v.get('level')}): {v.get('outcome')} - {v.get('method', '')[:120]}; "
                     f"provenance: {(v.get('evidence') or {}).get('provenance', '-')}; "
                     f"tolerance: {(v.get('evidence') or {}).get('tolerance', '-')}")
    if r.get("acceptance"):
        a = r["acceptance"][-1]
        lines.append(f"  accepted by {a.get('by')} at {a.get('at')} (acceptance is not a correctness claim)")
    return lines


# ---------------------------------------------------------------------- reuse checks
def reuse_problems(context, library: Library, entry: dict) -> list[str]:
    """Why a stored version may not be reused now (empty = it may): integrity, dependencies, static check,
    contract. Input grants and the sandbox are checked again by run_model_script itself for every run."""
    from champion.execution.scripts import python_findings

    problems = []
    try:
        code = library.code(entry["script_id"], entry["sha256"])
    except LibraryError as exc:
        return [str(exc)]
    recorded = entry.get("dependencies") or {}
    current = installed_versions([k for k in recorded if k != "python"])
    for name, version in recorded.items():
        if name == "python":
            if str(current.get("python", "")).split(".")[:2] != str(version).split(".")[:2]:
                problems.append(f"Python {current.get('python')} now, {version} when it was stored")
        elif current.get(name) != version:
            problems.append(f"{name} {current.get(name) or 'not installed'} now, {version} when it was stored")
    errors = [f for f in python_findings(code) if f.level == "error"]
    if errors:
        problems.append(f"the static check now finds {len(errors)} error(s): {errors[0]}")
    from champion.specialists.pydyna.model_run import SCHEMA_VERSIONS
    if entry.get("contract") not in SCHEMA_VERSIONS:
        problems.append(f"result contract {entry.get('contract')} is not supported ({', '.join(SCHEMA_VERSIONS)})")
    return problems


# ---------------------------------------------------------------------- context
def library_for(context) -> Library | None:
    config = getattr(context, "config", None)
    if config is None or not config.get("pydyna.library_enabled", True):
        return None
    folder = config.get("pydyna.library_folder") or ""
    working = getattr(context, "working_directory", None)
    try:
        return Library(Path(folder) if folder else default_folder(), working=working)
    except LibraryError:
        return None


def library_problem(context) -> str:
    config = getattr(context, "config", None)
    if config is None or not config.get("pydyna.library_enabled", True):
        return "the script library is off (pydyna.library_enabled: false)"
    folder = config.get("pydyna.library_folder") or ""
    return folder_problem(Path(folder) if folder else default_folder(), getattr(context, "working_directory", None)) or ""


def acceptors(context) -> list[str]:
    config = getattr(context, "config", None)
    names = list(config.get("pydyna.library_acceptors", []) or []) if config is not None else []
    return names or [getpass.getuser()]


# ---------------------------------------------------------------------- run hook (trusted: from run.json)
def script_id_of(path: str) -> str:
    stem = Path(path).stem
    return stem if ID_RE.match(stem) else re.sub(r"[^A-Za-z0-9_.-]", "_", stem)[:80] or "script"


def record_run(context, record: dict, *, passed: bool, schema: str, tool: str = "run_model_script") -> list[str]:
    """Store the script version that ran and one execution record; returns Champion's library line(s).
    The code is taken from the original script file only when its SHA-256 still equals the one that ran."""
    library = library_for(context)
    if library is None:
        problem = library_problem(context)
        return [f"  Script library: not recorded ({problem})"] if problem and "is off" not in problem else []
    script, sha = str(record.get("script") or ""), str(record.get("sha256") or "")
    try:
        code_bytes = Path(script).read_bytes()
    except OSError as exc:
        return [f"  Script library: not recorded (the script cannot be read again: {exc.strerror})"]
    if hashlib.sha256(code_bytes).hexdigest() != sha:
        return ["  Script library: not recorded (the script changed after the run)"]
    try:
        code = code_bytes.decode("utf-8")
        sid = script_id_of(script)
        identity = (record.get("input_facts") or {}).get("model_identity") or {}
        entry = library.register(sid, code, {
            "requirement": (getattr(context, "task_request", "") or getattr(context, "user_request", "") or "")[:2000],
            "tool": tool, "interpreter": record.get("interpreter"), "dependencies": dependencies_for(code),
            "inputs": sorted(n for n in (record.get("inputs") or {}) if n == "model") or ["model"],
            "contract": "1.0"})
        entry = library.add(sid, sha, "execution", {
            "passed": bool(passed), "result_schema": schema, "exit_code": record.get("exit_code"),
            "run_folder": record.get("run_folder"), "static_errors": 0,
            "static_findings": len(record.get("findings") or []),
            "model_fingerprint": identity.get("fingerprint"), "model_complete": identity.get("complete"),
            "model_root": identity.get("root"), "review": (record.get("review") or {}).get("decision"),
            # Phase R (O1): the versions the run's interpreter had, as measured once for run.json (CR-MC8);
            # "dependencies" above stays the reuse-compatibility key (Champion's Python, T1.5a-F)
            "environment": record.get("environment")})
    except (LibraryError, OSError, UnicodeDecodeError) as exc:
        return [f"  Script library: not recorded ({str(exc)[:200]})"]
    lines = [f"  Script library: {status_line(entry)}"]
    differ = version_difference(entry.get("dependencies") or {}, record.get("environment") or {})
    if differ:
        lines.append(f"  Script library: the run's interpreter has other versions than Champion's: {differ}")
    return lines


def version_difference(dependencies: dict, environment: dict) -> str:
    """'' or "name: Champion x, run y; ..." for the tracked packages both name (Phase R, O1)."""
    packages = dict(environment.get("packages") or {})
    if environment.get("python"):
        packages["python"] = environment["python"]
    return "; ".join(f"{name}: Champion {dependencies[name]}, run {packages[name]}" for name in sorted(dependencies)
                     if name in packages and packages[name] != dependencies[name])


# ---------------------------------------------------------------------- user commands (CR-23.8 handlers)
def library_command(context, argument: str) -> str:
    library = library_for(context)
    if library is None:
        return "Script library: " + (library_problem(context) or "not available")
    words = argument.split()
    if not words:
        ids = library.script_ids()
        if not ids:
            return f"Script library ({library.root}): empty. Scripts are stored when run_model_script runs them."
        lines = [f"Script library ({library.root}): {len(ids)} script(s)"]
        for sid in ids:
            for sha, entry, problem in library.versions(sid):
                lines.append("  " + (status_line(entry) if entry else f"{sid} {sha[:8]}: {problem}"))
        lines.append("Details: /library <script_id> [sha8]. Accept a version: /accept <script_id> <sha8>.")
        return "\n".join(lines)
    try:
        if len(words) == 1:
            versions = library.versions(words[0])
            if not versions:
                return f"Script library: no script {words[0]}"
            out = []
            for sha, entry, problem in versions:
                out += describe_entry(entry) if entry else [f"{words[0]} {sha[:8]}: {problem}"]
            return "\n".join(out)
        return "\n".join(describe_entry(library.find(words[0], words[1])))
    except LibraryError as exc:
        return f"Script library: {exc}"


def accept_command(context, argument: str) -> str:
    """/accept <script_id> <sha8> [note]: the user's acceptance of that exact version (never correctness)."""
    words = argument.split(maxsplit=2)
    if len(words) < 2:
        return "Not accepted: use /accept <script_id> <sha8> [note] (see /library)"
    library = library_for(context)
    if library is None:
        return "Not accepted: " + (library_problem(context) or "the script library is not available")
    user = getpass.getuser()
    if user not in acceptors(context):
        return f"Not accepted: {user} is not in pydyna.library_acceptors ({', '.join(acceptors(context))})"
    try:
        entry = library.find(words[0], words[1])
    except LibraryError as exc:
        return f"Not accepted: {exc}"
    if "EXECUTION_PASSED" not in states(entry):
        return (f"Not accepted: {short(entry)} has no passed run with a valid result.json yet "
                "(acceptance needs at least one)")
    if (entry.get("records") or {}).get("acceptance"):
        return f"Already accepted: {status_line(entry)}"
    entry = library.add(entry["script_id"], entry["sha256"], "acceptance",
                        {"by": user, "note": words[2][:300] if len(words) > 2 else "", "via": "/accept"})
    return (f"Accepted {short(entry)} (SHA-256 {entry['sha256']}) by {user}. Acceptance means you accept this "
            "exact version for reuse; it does not mean its results are engineering-correct. Any change of the "
            f"script is a new version that is not accepted.\n{status_line(entry)}")


# ---------------------------------------------------------------------- agent tools (read; reuse writes one file)
def search_text(context, query: str) -> str:
    library = library_for(context)
    if library is None:
        return "Script library: " + (library_problem(context) or "not available")
    words = [w for w in re.findall(r"[a-z0-9_]+", (query or "").lower()) if len(w) > 2]
    found = []
    for sid in library.script_ids():
        for sha, entry, problem in library.versions(sid):
            if entry is None:
                continue
            text = f"{sid} {entry.get('requirement', '')}".lower()
            score = sum(1 for w in words if w in text)
            if score or not words:
                found.append((score, entry))
    if not found:
        return "Script library: no stored script matches; write a new script."
    # T1.5a-MC-W P5 (F5): per script, an ACCEPTED version that can still be reused first, then the newest
    # reusable one; older versions are OUTDATED, versions that cannot be reused now say why
    newest: dict[str, dict] = {}
    for _score, entry in found:
        if entry.get("created", "") >= newest.get(entry["script_id"], {}).get("created", ""):
            newest[entry["script_id"]] = entry
    ranked = []
    for score, entry in found:
        problems = reuse_problems(context, library, entry)
        accepted = bool((entry.get("records") or {}).get("acceptance"))
        ranked.append((-score, 0 if problems == [] else 1, 0 if accepted else 1,
                       "".join(chr(0x10FFFF - ord(c)) for c in entry.get("created", "")), entry, problems))
    ranked.sort(key=lambda item: item[:4])
    lines = ["Script library matches (best first; reuse one only if its requirement is the user's question):"]
    recommended: set[str] = set()
    for _s, _p, _a, _c, entry, problems in ranked[:8]:
        sid = entry["script_id"]
        if problems:
            mark = "NOT REUSABLE now: " + "; ".join(problems)[:240]
        elif sid not in recommended:
            recommended.add(sid)
            mark = "RECOMMENDED"
        elif newest[sid]["sha256"] != entry["sha256"]:
            mark = f"OUTDATED: newer version {newest[sid]['sha256'][:8]}"
        else:
            mark = "not preferred (an accepted version exists)"
        lines.append(f"- [{mark}] {status_line(entry)}; requirement: {str(entry.get('requirement', ''))[:200]}")
    lines.append("Reuse: library_use(script_id, sha8) puts that exact version into the working folder; then "
                 "run it with run_model_script. Champion checks it again before every run.")
    return "\n".join(lines)


def use_text(context, script_id: str, sha8: str) -> str:
    library = library_for(context)
    if library is None:
        return "Not reused: " + (library_problem(context) or "the script library is not available")
    try:
        entry = library.find(script_id, sha8)
    except LibraryError as exc:
        return f"Not reused: {exc}"
    problems = reuse_problems(context, library, entry)
    if problems:
        return "Not reused: " + "; ".join(problems) + ". Write or repair a script instead."
    code = library.code(entry["script_id"], entry["sha256"])
    target = Path(context.working_directory) / f"{entry['script_id']}.py"
    if target.exists():
        if not target.is_symlink() and hashlib.sha256(target.read_bytes()).hexdigest() == entry["sha256"]:
            return (f"{target} already holds {short(entry)} (same SHA-256). Run it with run_model_script.\n"
                    f"{status_line(entry)}")
        return (f"Not reused: {target} exists with other content; Champion does not overwrite it. Ask the user, "
                "or repair that file with file_edit.")
    from champion.tools.edit import create_file

    created = create_file(context, str(target), code, agent="PyDyna/Model")
    return (f"Reused {short(entry)} from the script library: {created.splitlines()[0]}\n{status_line(entry)}\n"
            "Run it with run_model_script; the static check, reviewer, approval and result check apply again.")


def make_library_tools():
    from agents import function_tool

    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.tools.guard import requires, run_guarded

    if not has_rule("library_search"):
        register(ToolRule("library_search", "read", "Search Champion's PyDyna script library (read only)"))
    if not has_rule("library_use"):
        register(ToolRule("library_use", "edit", "Put a stored script version into the working folder"))

    async def library_search(ctx: RunContextWrapper, query: str) -> str:
        """Search Champion's library of model scripts that already ran (with their states: execution passed,
        tested, engineering verified, accepted by the user). Use it before writing a new model script.

        Args:
            query: The user's question in a few words (for example "materials MID keyword include file").
        """
        return await run_guarded(ctx, "library_search", {"query": query}, lambda: search_text(ctx.context, query))

    async def library_use(ctx: RunContextWrapper, script_id: str, sha8: str) -> str:
        """Reuse a stored script version: Champion checks its integrity, dependencies, static check and
        contract, then writes it into the working folder as <script_id>.py (never over another file).

        Args:
            script_id: The script id from library_search.
            sha8: The first 8 (or more) hex digits of its SHA-256 from library_search.
        """
        audit = {"script_id": script_id, "sha8": sha8}
        return await run_guarded(ctx, "library_use", audit, lambda: use_text(ctx.context, script_id, sha8))

    return (function_tool(library_search, is_enabled=requires("read")),
            function_tool(library_use, is_enabled=requires("edit")))
