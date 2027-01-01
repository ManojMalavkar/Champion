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


def record_correction(context: Any, path: str, result: str, before: str | None, source: dict,
                      approval: dict | None) -> list[str]:
    """T1.5a-MC-W (decisions 3-4): after an applied correction, its structured record - kept for the next check
    of that model (run.json trace, memory on or off) and, memory on, in the check history (run_links). Never
    changes the edit; nothing is recorded for an edit that was not applied."""
    from champion.specialists.pydyna.check_links import correction_record, sha256
    from champion.specialists.pydyna.model_trace import engineering_request

    if not str(result).startswith("Edited "):
        return []
    file = str(target(context, path))
    root = tree_files(context)[0].get(file)
    if root is None:
        return []
    match = re.search(r"Change #(\d+)", str(result))
    record = correction_record(
        root=root, file=file, before=before or "", after=sha256(file) or "",
        change=int(match.group(1)) if match else None, source_run=source.get("run"),
        source_folder=str(source.get("folder") or ""), source_check_id=source.get("check"),
        approval=approval or {"decision": "approved", "at": ""}, request=engineering_request(context))
    try:
        note_correction(context, root, json.dumps(record, sort_keys=True))
    except Exception:  # noqa: BLE001 - tracing never changes the edit
        pass
    where = (f"source check run #{source['run']}" if source.get("run") else
             f"source check run folder {source['folder']}" if source.get("folder") else
             "no source check (the user specified the change)")
    lines = [f"Correction {record['correction_id']} recorded: {where}"
             + (f", check {record['source_check']}" if record["source_check"] else "")
             + f"; {Path(file).name} SHA-256 {record['before_sha256'][:12]}... -> {record['after_sha256'][:12]}...; "
             f"{record['approval']['decision']} {record['approval']['at'][:19]}; change #{record['change_id']} "
             f"(/undo {record['change_id']} takes it back)"]
    if not source.get("folder"):
        lines.append(f"Revalidation: nothing has checked this change yet - recheck {root} with a model check")
    memory = getattr(context, "memory", None)
    if memory is None or getattr(memory, "checks", None) is None:
        return lines
    try:
        run_id = memory.add_correction(record)
    except Exception as exc:  # noqa: BLE001 - a history problem never changes the edit
        memory.problem(f"check history: {type(exc).__name__}: {exc}")
        run_id = None
    if run_id is None:
        return [*lines, "Check history (memory): correction NOT recorded (/memory shows the problem)"]
    return [*lines, f"Check history (memory): correction linked to check run #{run_id}" if run_id else
            f"Check history (memory): correction {record['correction_id']} recorded (no source check)"]


# T1.5a-MC-W F10: a missing input the user can give, distinct from a refusal of the route
MISSING_NOTE = ("missing context (not a policy refusal) at PyDyna/Model model_edit: ask the user to name the model "
                "file (absolute path, a path relative to the working folder {work}, or its file name there); do not "
                "try another tool, specialist or shell command")


def blocked(context: Any, tool: str, path: str, reason: str, kind: str | None = None) -> None:
    """F10: record a refused model change of this turn (missing context or policy; R6: ``kind`` given, e.g.
    precondition)."""
    from champion.policy.blocked_edits import MISSING_CONTEXT, POLICY, record

    kind = kind or (MISSING_CONTEXT if "missing context (not a policy refusal)" in reason else POLICY)
    record(context, kind, "PyDyna/Model", tool, path, reason.split(" - missing context")[0])


def problem(context: Any, path: str) -> str | None:
    file = target(context, path)
    if file == PACKAGE_ROOT or PACKAGE_ROOT in file.parents:
        return f"{file} is inside Champion's own code"
    if not is_model_file(file):
        return f"{file.name} is not an LS-DYNA model file (.k .key .dyn .inc); model_edit changes model files only"
    files, roots = allowed_files(context)
    if not roots:
        return (f"no model was named by the user in this conversation; model_edit changes only files of a model the "
                f"user named (ask the user for the root deck path) - {MISSING_NOTE.format(work=context.working_directory)}")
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
            if is_model_file(target(context, path)):
                blocked(context, TOOL, path, reason)
            return f"BLOCKED: {reason}"
        if not args.get("dry_run"):  # R6: a precondition refusal of this file this turn holds for every route
            from champion.policy.blocked_edits import write_gate

            refusal = write_gate(context, str(target(context, path)))
            if refusal:
                return (f"BLOCKED: {refusal}. Nothing was changed; do not try this change again with model_edit or "
                        "another tool in this request. Tell the user the reason.")
        from champion.policy.models import model_edit_scope
        from champion.specialists.pydyna.check_links import (ApprovalWatch, find_source, resolve_source, sha256,
                                                             source_check)

        given = args.pop("source_run", None)
        raw = json.dumps(args)
        file = str(target(context, path))
        root = tree_files(context)[0].get(file, file)
        source: dict = {}
        if given not in (None, ""):  # T1.5a-MC-W: the named source check must support this exact change
            folder, row, run_id, reason = resolve_source(context, str(given))
            label = f"check run #{run_id}" if run_id else f"check run {folder}"
            if reason is None:
                check, reason = source_check(folder, row, file, args, label)
            if reason:
                audit = getattr(context, "audit", None)
                if audit is not None:
                    audit.record(tool=TOOL, arguments={"path": path, "source_run": str(given)},
                                 access_level=context.level.name, decision="deny", reason=f"model_edit: {reason}",
                                 agent="Model")
                return f"BLOCKED: {reason}. Nothing was changed."
            source = {"run": run_id, "folder": str(folder), "check": check}
        elif not args.get("dry_run"):
            folder, row, run_id, check = find_source(context, root, file, args)
            if folder is not None:
                source = {"run": run_id, "folder": str(folder), "check": check}
        before = sha256(file)
        with ApprovalWatch(context) as watch, model_edit_scope():  # T1.5a-MC-W P1: the one path to change a model
            result = await file_edit.on_invoke_tool(ctx, raw)
        lines = [] if args.get("dry_run") else record_correction(context, path, result, before, source, watch.answer)
        if lines:  # MC-V: Champion's own history lines are mandatory result notices (chat and TUI)
            from champion.core.requests import remember_result_notices
            remember_result_notices(context, "latest-correction-link", lines)
        return "\n".join([str(result), *lines]) if lines else result

    schema = json.loads(json.dumps(file_edit.params_json_schema))
    schema["properties"]["source_run"] = {
        "anyOf": [{"type": "string"}, {"type": "null"}], "default": None,
        "description": "The check run that proposed this correction: its number (\"11\", from check_runs or the "
                       "check result) or its run folder. Champion checks that it proposes exactly this change and "
                       "that the model is unchanged since. Leave null only when the user specified the change."}
    if "required" in schema:
        schema["required"] = [*schema["required"], "source_run"]
    return dataclasses.replace(file_edit, name=TOOL, description=DESCRIPTION, on_invoke_tool=invoke,
                               params_json_schema=schema)
