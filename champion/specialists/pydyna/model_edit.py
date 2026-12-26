"""T1.5a-MC5 (9 Dec 2026): ``model_edit`` - the Model sub-agent's only way to change an LS-DYNA model.

It is the core ``file_edit`` (same arguments, same streaming patch, change list, audit, /undo, and the MC4
approval that asks the user for every model change) with two extra rules, enforced here:

* the file is a model file (.k .key .dyn .inc, ``champion.policy.models``);
* the file is a readable file of the include tree of a model the user named in this conversation
  (``context.recent_model_files``, taken from the user's own messages, CR-23.7) - never another file, never a
  file the model or a script named.

A refused call is audited (decision deny) and returns ``BLOCKED: ...``. Nothing else is new: no second patch
engine, no second approval.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from champion.policy.models import is_model_file
from champion.policy.scope import PolicyDenied
from champion.specialists.pydyna.guard import PACKAGE_ROOT, target
from champion.specialists.pydyna.model_files import OK, model_tree
from champion.specialists.pydyna.model_trace import note_correction

TOOL = "model_edit"
DESCRIPTION = (
    "Change a file of the user's LS-DYNA model (a correction the user asked for). Same arguments as file_edit: "
    "path, edits (or old_text / new_text), expected_sha256 (from filesystem_read or file_hash of that file), "
    "dry_run. Only files of the include tree of a model the user named in this conversation can be changed. "
    "Champion shows the user the diff and asks before every change; a no changes nothing. Every change is in "
    "/changes and /undo takes it back.")


def tree_files(context: Any) -> tuple[dict[str, str], list[str]]:
    """({readable model file: its root deck (real path)}, the roots the user named)."""
    roots = list(getattr(context, "recent_model_files", None) or [])
    files: dict[str, str] = {}
    for root in roots:
        try:
            tree = [f for f in model_tree(context, root) if f.status == OK]
        except (PolicyDenied, OSError):
            continue
        for f in tree:
            files.setdefault(f.path, tree[0].path)
    return files, roots


def allowed_files(context: Any) -> tuple[set[str], list[str]]:
    """(readable model files of the models the user named, those roots)."""
    files, roots = tree_files(context)
    return set(files), roots


def correction_ref(context: Any, path: str, result: str) -> tuple[str, str] | None:
    """(root deck, "change #N <file> sha256 <new>") of an applied correction, None when nothing was applied."""
    if not str(result).startswith("Edited "):
        return None
    file = str(target(context, path))
    root = tree_files(context)[0].get(file)
    if root is None:
        return None
    match = re.search(r"Change #(\d+)", str(result))
    digest = hashlib.sha256(Path(file).read_bytes()).hexdigest()
    return root, f"change #{match.group(1) if match else '?'} {file} sha256 {digest}"


def link_line(context: Any, path: str, result: str) -> str:
    """After an applied correction: kept for the next check run of that model (run.json trace, memory on or
    off) and, memory on, linked to the check run of that model. Never changes the edit."""
    try:
        found = correction_ref(context, path, result)
        if found is not None:
            note_correction(context, *found)
    except Exception:  # noqa: BLE001 - tracing never changes the edit
        found = None
    memory = getattr(context, "memory", None)
    if found is None or memory is None or getattr(memory, "checks", None) is None:
        return ""
    try:
        root, ref = found
        run_id = memory.link_correction(root, ref)
    except Exception as exc:  # noqa: BLE001 - a history problem never changes the edit
        memory.problem(f"check history: {type(exc).__name__}: {exc}")
        return "Check history (memory): correction NOT linked (/memory shows the problem)"
    return f"Check history (memory): correction linked to check run #{run_id}" if run_id else ""


def problem(context: Any, path: str) -> str | None:
    file = target(context, path)
    if file == PACKAGE_ROOT or PACKAGE_ROOT in file.parents:
        return f"{file} is inside Champion's own code"
    if not is_model_file(file):
        return f"{file.name} is not an LS-DYNA model file (.k .key .dyn .inc); model_edit changes model files only"
    files, roots = allowed_files(context)
    if not roots:
        return ("no model was named by the user in this conversation; model_edit changes only files of a model the "
                "user named (ask the user for the root deck path)")
    if str(file) not in files:
        return (f"{file} is not a readable file of the model the user named ({', '.join(roots)}); model_edit "
                "changes only files of that model's include tree")
    return None


def make_model_edit_tool(file_edit: Any) -> Any:
    """``model_edit``: the core file_edit limited to the files of the user's model (see the module text)."""
    from champion.policy.tool_policy import ToolRule, has_rule, register

    if not has_rule(TOOL):
        register(ToolRule(TOOL, "write", "Change a file of the user's LS-DYNA model (asks the user every time)"))

    async def invoke(ctx: Any, raw: str) -> Any:
        context = ctx.context
        try:
            args = json.loads(raw or "{}")
        except ValueError:
            args = {}
        path = args.get("path") if isinstance(args, dict) else None
        if not isinstance(path, str) or not path.strip():
            return await file_edit.on_invoke_tool(ctx, raw)  # the core tool reports the bad arguments
        reason = problem(context, path)
        if reason:
            audit = getattr(context, "audit", None)
            if audit is not None:
                audit.record(tool=TOOL, arguments={"path": path}, access_level=context.level.name, decision="deny",
                             reason=f"model_edit: {reason}", agent="Model")
            return f"BLOCKED: {reason}"
        from champion.policy.models import model_edit_scope

        with model_edit_scope():  # T1.5a-MC-W P1: the one path allowed to change a model file
            result = await file_edit.on_invoke_tool(ctx, raw)
        line = link_line(context, path, result)
        if line:  # MC-V: Champion's own history line is a mandatory result notice (chat and TUI)
            from champion.core.requests import remember_result_notices
            remember_result_notices(context, "latest-correction-link", [line])
        return f"{result}\n{line}" if line else result

    return dataclasses.replace(file_edit, name=TOOL, description=DESCRIPTION, on_invoke_tool=invoke)
