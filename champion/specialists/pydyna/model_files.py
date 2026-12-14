"""T1.5a-M0.2 (9 Dec 2026): the files of an LS-DYNA model - the root deck and its *INCLUDE tree - found by
Champion's own code, with the user's access checked for every file.

Rules (LS-DYNA keyword format): a keyword line starts with ``*``, a comment line with ``$``. Every ``*INCLUDE...``
keyword except ``*INCLUDE_PATH`` / ``*INCLUDE_PATH_RELATIVE`` names a file on its first data line (a line ending
with `` +`` continues on the next one; ``*INCLUDE_TRANSFORM`` and others have more cards after it, which are not
names). ``*INCLUDE_PATH`` lists folders to search; ``*INCLUDE_PATH_RELATIVE`` folders relative to the root deck's
folder. A relative name is looked up in the including file's folder, the root deck's folder, then the include
paths. Every candidate goes through the access check before Champion looks at it, in that order: the first
candidate without read access makes the include "not authorized" (LS-DYNA would take that file if it is there;
Champion cannot look, and never opens it); a name found nowhere is "missing".

The scan reads only keyword lines and the lines right after an include keyword, line by line (large decks are
fine). Limits: MAX_FILES files, MAX_DEPTH levels; a file included again (or in a cycle) is listed once.

T1.5a-MC3 (9 Dec 2026): ``model_identity`` - the content fingerprint of a model. Canonical model identity belongs
to the Vehicle Model track (T6, PLAN.md D-MC1); until T6 is built it lives here, behind this one function, and
T6 takes it over without a second scanner. SHA-256 of every readable file; the fingerprint is the SHA-256 of the
sorted lines "<path relative to the root deck's folder> <SHA-256>", so a copy of the model in another folder
has the same fingerprint and one changed byte gives a new one. The identity is complete only when every file of
the tree was read and hashed; otherwise it says "incomplete" and why, and the check goes on (D-MC8).
"""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from agents import RunContextWrapper

from champion.policy.scope import PolicyDenied, check_path, resolve_input

MAX_FILES, MAX_DEPTH = 2000, 30
OK, MISSING, DENIED, REPEATED, NOT_FILE = "ok", "missing", "not authorized", "already listed", "not a regular file"


@dataclass
class ModelFile:
    path: str            # the real path when found, else the name as written
    status: str          # ok | missing | not authorized | already listed | not a regular file
    included_by: str     # "" for the root deck
    line: int            # line of the *INCLUDE keyword in included_by (0 for the root)
    name: str            # the file name as written in the deck
    keyword: str         # *INCLUDE, *INCLUDE_TRANSFORM, ... ("" for the root)
    depth: int
    reason: str = ""
    size: int | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def _scan(path: Path):
    """(include entries [(keyword, name, line)], include path folders [(relative, folder)]) of one file."""
    includes, folders = [], []
    keyword, start, pending, in_path = None, 0, "", None
    with open(path, "rb") as handle:
        for number, raw in enumerate(handle, 1):
            if raw[:1] == b"*":
                if pending and keyword:
                    includes.append((keyword, pending, start))
                upper = raw.split(None, 1)[0].decode("latin-1").upper() if raw.strip() else ""
                keyword, pending, in_path = None, "", None
                if upper.startswith("*INCLUDE_PATH"):
                    in_path = upper.startswith("*INCLUDE_PATH_RELATIVE")
                elif upper.startswith("*INCLUDE"):
                    keyword, start = upper, number
                continue
            if raw[:1] == b"$":
                continue
            text = raw.decode("latin-1").rstrip("\r\n").rstrip()
            if in_path is not None:
                if text.strip():
                    folders.append((in_path, text.strip().strip("'\"")))
                continue
            if keyword is not None and text.strip():
                if text.endswith(" +"):
                    pending += text[:-2].strip()
                    continue
                includes.append((keyword, (pending + text.strip()).strip("'\""), start))
                keyword, pending = None, ""
    if pending and keyword:
        includes.append((keyword, pending, start))
    return includes, folders


def _candidates(name: str, including: Path, root_dir: Path, folders: list[Path]) -> list[Path]:
    if name.startswith("~"):
        name = os.path.expanduser(name)
    if os.path.isabs(name):
        return [Path(os.path.normpath(name))]
    seen, found = set(), []
    for base in (including.parent, root_dir, *folders):
        candidate = Path(os.path.normpath(base / name))
        if candidate not in seen:
            seen.add(candidate)
            found.append(candidate)
    return found


def model_tree(context, root: str) -> list[ModelFile]:
    """The root deck and its include tree with a status per file. The root itself must be readable
    (PolicyDenied otherwise)."""
    level, work = context.level, context.working_directory
    limit = context.config.get("files.max_model_bytes")
    root_path = resolve_input(level, work, root, max_bytes=limit)
    files = [ModelFile(str(root_path), OK, "", 0, root, "", 0, size=root_path.stat().st_size)]
    listed = {str(root_path)}
    folders: list[Path] = []
    queue = [(root_path, 0)]
    while queue:
        current, depth = queue.pop(0)
        includes, paths = _scan(current)
        for relative, folder in paths:
            base = root_path.parent if relative else current.parent
            folder_path = Path(os.path.normpath(folder if os.path.isabs(folder) else base / folder))
            if folder_path not in folders:
                folders.append(folder_path)
        for keyword, name, line in includes:
            if len(files) >= MAX_FILES:
                files.append(ModelFile(name, MISSING, str(current), line, name, keyword, depth + 1,
                                       f"not followed: more than {MAX_FILES} files"))
                continue
            files.append(_resolve(context, name, keyword, line, current, root_path.parent, folders, depth + 1,
                                  listed, limit, queue))
    return files


def _resolve(context, name, keyword, line, current, root_dir, folders, depth, listed, limit, queue) -> ModelFile:
    missing = []
    for candidate in _candidates(name, current, root_dir, folders):
        try:
            check_path(context.level, context.working_directory, str(candidate), "read")
        except PolicyDenied as exc:
            # AM5 kit (9 Dec 2026): LS-DYNA would use this place if the file is there; Champion cannot look, so
            # the include is "not authorized" (a later readable match could be the wrong file)
            return ModelFile(name, DENIED, str(current), line, name, keyword, depth,
                             f"{exc}" + (f" (looked first in: {', '.join(missing)})" if missing else ""))
        if not os.path.lexists(candidate):
            missing.append(str(candidate))
            continue
        try:
            real = resolve_input(context.level, context.working_directory, str(candidate), max_bytes=limit)
        except PolicyDenied as exc:
            return ModelFile(str(candidate), NOT_FILE, str(current), line, name, keyword, depth, str(exc))
        if str(real) in listed:
            return ModelFile(str(real), REPEATED, str(current), line, name, keyword, depth,
                             "this file is already in the list (included again or a cycle)")
        listed.add(str(real))
        if depth < MAX_DEPTH:
            queue.append((real, depth))
        reason = "" if depth < MAX_DEPTH else f"its own includes not followed: more than {MAX_DEPTH} levels"
        return ModelFile(str(real), OK, str(current), line, name, keyword, depth, reason, real.stat().st_size)
    return ModelFile(name, MISSING, str(current), line, name, keyword, depth, "not found; looked for " + "; ".join(missing))


def _relative(path: str, root_dir: str) -> str:
    relative = os.path.relpath(path, root_dir)
    return path if relative.startswith("..") else relative


def model_identity(files: list[ModelFile], *, timeout_seconds: float = 600.0) -> dict:
    """The content identity of a model tree (MC3): fingerprint, complete or not (with the reasons), and the
    SHA-256 of every file read. Never raises for a file problem: the identity becomes incomplete."""
    root_dir = os.path.dirname(files[0].path)
    hashed, incomplete = [], []
    deadline = time.monotonic() + timeout_seconds
    for f in files:
        if f.status == REPEATED:
            continue  # the same file is already in the list
        if f.status != OK:
            incomplete.append(f"{f.name}: {f.status}")
            continue
        if time.monotonic() > deadline:
            incomplete.append(f"{f.name}: not hashed (time limit of {timeout_seconds:.0f} s)")
            continue
        digest = hashlib.sha256()
        try:
            with open(f.path, "rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(block)
        except OSError as exc:
            incomplete.append(f"{f.name}: not hashed ({exc.strerror or exc})")
            continue
        hashed.append({"path": f.path, "relative": _relative(f.path, root_dir), "sha256": digest.hexdigest(),
                       "size": f.size})
    if any(f.reason.startswith("its own includes not followed") or f.reason.startswith("not followed") for f in files):
        incomplete.append("the include tree was cut at Champion's limits")
    lines = sorted(f"{h['relative']} {h['sha256']}" for h in hashed)
    fingerprint = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest() if hashed else None
    return {"fingerprint": fingerprint, "complete": not incomplete and bool(hashed), "root": files[0].path,
            "files": hashed, "incomplete": incomplete[:50], "method": "sha256 of sorted 'relative-path sha256' lines"}


def describe_identity(identity: dict) -> str:
    fingerprint = identity["fingerprint"]
    if not fingerprint:
        return "Model identity (Champion): no file could be hashed; the identity is INCOMPLETE"
    if identity["complete"]:
        return (f"Model identity (Champion): fingerprint {fingerprint[:16]}... (complete: {len(identity['files'])} "
                "file(s), SHA-256 of each)")
    return (f"Model identity (Champion): fingerprint {fingerprint[:16]}... INCOMPLETE - it covers the "
            f"{len(identity['files'])} file(s) read; not covered: " + "; ".join(identity["incomplete"][:5])
            + (f" ... and {len(identity['incomplete']) - 5} more" if len(identity["incomplete"]) > 5 else ""))


def unread_notices(files: list[ModelFile]) -> list[str]:
    """CR-24.10: one trusted formatter shared by model_files, runs and final rendering.

    Preserve the existing run warning text. Do not accept warnings from generated result.json.
    """
    from champion.specialists.pydyna.model_run import _whole

    problems = [f for f in files if f.status in (MISSING, DENIED, NOT_FILE)]
    lines = [f"NOT READ [{f.status}]: {f.name} (from {f.included_by} line {f.line}, {f.keyword})"
             f"{': ' + _whole(f.reason) if f.reason else ''}" for f in problems]
    if problems:
        lines.append("The results above do not include the content of these files: they are INCOMPLETE.")
    return lines


def describe(files: list[ModelFile]) -> str:
    counts = {}
    for f in files:
        counts[f.status] = counts.get(f.status, 0) + 1
    head = (f"Model files of {files[0].path}: {len(files)} entries ("
            + ", ".join(f"{n} {s}" for s, n in counts.items()) + ")")
    lines = [head]
    for f in files[:300]:
        where = f" (from {Path(f.included_by).name} line {f.line}, {f.keyword})" if f.included_by else " (root deck)"
        lines.append(f"{'  ' * f.depth}- [{f.status}] {f.path}{where}{': ' + f.reason if f.reason else ''}")
    if len(files) > 300:
        lines.append(f"... and {len(files) - 300} more")
    problems = [f for f in files if f.status in (MISSING, DENIED, NOT_FILE)]
    if problems:
        lines.append(f"NOT READ: {len(problems)} include file(s) are missing or not authorized; results that "
                     "depend on them are incomplete.")
    return "\n".join(lines)


def make_model_files_tool():
    """The agent tool ``model_files(path)``: the include tree with statuses (read right; nothing is run)."""
    from agents import function_tool

    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.tools.guard import requires, run_guarded

    if not has_rule("model_files"):
        register(ToolRule("model_files", "read", "List an LS-DYNA model's files: the root deck and its *INCLUDE tree"))

    async def model_files(ctx: RunContextWrapper, path: str) -> str:
        """List the files of an LS-DYNA model: the root deck and every *INCLUDE file it reaches, recursively,
        with a status per file (ok, missing, not authorized, already listed). Champion checks the user's read
        access for every file. Use it before writing a model-analysis script, and report missing or
        not authorized files.

        Args:
            path: The root deck (.k, .key, .dyn); relative paths start at the working folder.
        """
        audit = {"path": path}

        def action() -> str:
            files = model_tree(ctx.context, path)
            audit["files"] = len(files)
            audit["problems"] = [f.path for f in files if f.status in (MISSING, DENIED, NOT_FILE)][:20]
            from champion.core.requests import remember_result_notices

            notices = ["Engineering correctness: not verified", *unread_notices(files)]
            remember_result_notices(ctx.context, str(files[0].path), notices)
            return describe(files) + "\n" + "\n".join(notices)

        return await run_guarded(ctx, "model_files", audit, action)

    return function_tool(model_files, is_enabled=requires("read"))


# CR-24.5 (AM5 round 1: the Model sub-agent read every model file with filesystem_read before writing its script;
# for a 302 MiB deck that cannot work): a bounded preview and keyword counts, computed by Champion in one pass.
PREVIEW_MAX_LINES = 60
PREVIEW_LINE_CHARS = 120
PREVIEW_KEYWORDS = 60


def preview(context, path: str, keyword: str = "", lines: int = 30) -> str:
    """Size, line count, keyword counts and at most ``lines`` lines (the start, or the first ``keyword`` block)."""
    check_path(context.level, context.working_directory, path, "read")
    target = Path(os.path.realpath(Path(context.working_directory) / os.path.expanduser(path)))
    if not target.is_file():
        raise PolicyDenied(f"{path} is not a regular file")
    lines = max(1, min(int(lines or 30), PREVIEW_MAX_LINES))
    wanted = keyword.strip().upper().lstrip("*")
    # CR-24.9: access is rechecked before cached evidence is consulted.
    before = target.stat()
    signature = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
    key = (str(target), wanted, lines, signature)
    cache = getattr(context, "preview_cache", None)
    if cache is None:
        context.preview_cache = cache = {}
    if key in cache:  # CR-24.12: kept for the task (a confirmation turn too); the file is unchanged
        return ("[Champion: the same preview was already given in this task and the file has not changed; "
                "use it - do not preview it again]\n" + cache[key])
    previews = getattr(context, "task_previews", None)
    if previews is not None:
        previews.append(f"{target.name} ({'*' + wanted if wanted else 'start'}, {lines} lines)")
    counts: dict[str, int] = {}
    shown: list[str] = []
    start = 0
    total = 0
    with open(target, "r", encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle, start=1):
            total = number
            if line.startswith("*"):
                name = line[1:].split()[0].split(",")[0].upper() if line[1:].split() else ""
                counts[name] = counts.get(name, 0) + 1
                if wanted and not start and (name == wanted or name.startswith(wanted + "_")):
                    start = number
            if (not wanted and number <= lines) or (start and number < start + lines):
                shown.append(f"{number:>8}: {line.rstrip()[:PREVIEW_LINE_CHARS]}")
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:PREVIEW_KEYWORDS]
    out = [f"Preview of {target} (Champion read it once; only these lines reach you):",
           f"size {target.stat().st_size} bytes, {total} lines, {sum(counts.values())} keyword lines, "
           f"{len(counts)} different keywords",
           "Keyword counts: " + ", ".join(f"*{k} {v}" for k, v in top) + (" ..." if len(counts) > len(top) else "")]
    if wanted and not start:
        out.append(f"*{wanted} does not occur in this file.")
    elif shown:
        out.append(f"Lines {'from the first *' + wanted if wanted else 'from the start'} (at most {lines}):")
        out += shown
    result = "\n".join(out)
    after = target.stat()
    if signature == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        if len(cache) >= 64:
            cache.pop(next(iter(cache)))
        cache[key] = result
    return result


def make_model_preview_tool():
    """The agent tool ``model_preview(path, keyword, lines)`` (read right)."""
    from agents import function_tool

    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.tools.guard import requires, run_guarded

    if not has_rule("model_preview"):
        register(ToolRule("model_preview", "read", "Preview an LS-DYNA model file: a few lines and keyword counts"))

    async def model_preview(ctx: RunContextWrapper, path: str, keyword: str = "", lines: int = 30) -> str:
        """Look at an LS-DYNA model file without loading it: its size, line count, how often each keyword occurs,
        and at most 60 lines - the start of the file, or the first block of one keyword (e.g. "*PART", "*MAT").
        Use it to learn the file's format before writing a script; the script reads the whole model.

        Args:
            path: A model file (root deck or include) the user may read.
            keyword: Optional keyword whose first block to show, with or without "*"; "" = the start of the file.
            lines: How many lines to show (1-60, default 30).
        """
        audit = {"path": path, "keyword": keyword, "lines": lines}
        return await run_guarded(ctx, "model_preview", audit, lambda: preview(ctx.context, path, keyword, lines))

    return function_tool(model_preview, is_enabled=requires("read"))
