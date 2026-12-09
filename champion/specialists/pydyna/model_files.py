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
"""

from __future__ import annotations

import os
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
            return describe(files)

        return await run_guarded(ctx, "model_files", audit, action)

    return function_tool(model_files, is_enabled=requires("read"))
