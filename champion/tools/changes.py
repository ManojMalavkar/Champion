"""Session change list and undo (step 4a, PLAN 4a.6b).

At a write level (1.2, 2.2, custom with write) writes run without an approval
prompt. Instead every change is recorded here (table ``changes`` of the audit
database) and shown to the user: one line after each turn with changes,
``/changes`` for the list, ``/undo`` and ``/undo N`` to take a change back.

Undo is offered for ``file_edit`` (reverse patch, checked with the file's
SHA-256), ``files_organize`` (moves back, created empty folders removed).
Writes through shell commands are listed but cannot be undone in step 4.
``/undo`` without a number undoes the last tool call's changes (its group);
``/undo N`` undoes entry N only. An undo needs a write level, checks the paths
again and is itself recorded.

Reverse patches are JSON files in ``<working folder>/.champion/backups/
<session>/`` (folder mode 700, files mode 600). ``.champion`` is blocked for
all agent tools, so no agent can change what ``/undo`` will write.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from pathlib import Path
from typing import Any

from champion.storage.audit import AuditBusy
from champion.core.context import ChampionContext
from champion.policy.scope import PolicyDenied, check_path, find_symlink
from champion.tools.filesystem import human_size
from champion.tools.guard import ToolError

INTERNAL = ".champion"


def agent_name(ctx: Any) -> str:
    return getattr(getattr(ctx, "agent", None), "name", "") or ""


def new_group() -> str:
    return uuid.uuid4().hex[:12]


def record(context: ChampionContext, *, tool: str, action: str, path: Path | str, agent: str = "",
           new_path: Path | str | None = None, size_before: int | None = None, size_after: int | None = None,
           detail: str = "", undo: dict | None = None, group_id: str = "") -> int:
    """Record one change; returns its number in this session's list (0 without an audit log)."""
    if context.audit is None:
        return 0
    return context.audit.record_change(tool=tool, action=action, path=str(path), agent=agent,
                                       new_path=None if new_path is None else str(new_path),
                                       size_before=size_before, size_after=size_after, detail=detail,
                                       undo=undo, group_id=group_id)


def backup_folder(context: ChampionContext) -> Path:
    """``<working folder>/.champion/backups/<session>``, created with mode 700."""
    session = context.audit.session_id if context.audit is not None else "no-session"
    folder = context.working_directory / INTERNAL / "backups" / session
    current = context.working_directory
    for part in (INTERNAL, "backups", session):
        current = current / part
        try:
            os.mkdir(current, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            raise ToolError(f"cannot create the undo folder {current} ({exc.strerror})") from None
    if find_symlink(folder) is not None:
        raise PolicyDenied(f"{folder} contains a symbolic link; undo data is not written there")
    return folder


def save_reverse_patch(context: ChampionContext, data: dict) -> str:
    folder = backup_folder(context)
    file = folder / f"{uuid.uuid4().hex}.json"
    payload = dict(data)
    for key in ("old", "new"):
        if key in payload:
            payload[key] = base64.b64encode(payload[key]).decode("ascii")
    if "hunks" in payload:  # step 4d: several blocks (forward offsets in the file before the edit)
        payload["hunks"] = [{"offset": h["offset"], "old": base64.b64encode(h["old"]).decode("ascii"),
                             "new": base64.b64encode(h["new"]).decode("ascii")} for h in payload["hunks"]]
    fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(payload, stream)
    return str(file)


def load_reverse_patch(record_file: str) -> dict:
    with open(record_file, encoding="utf-8") as stream:
        data = json.load(stream)
    for key in ("old", "new"):
        if key in data:
            data[key] = base64.b64decode(data[key])
    if "hunks" in data:
        data["hunks"] = [{"offset": h["offset"], "old": base64.b64decode(h["old"]), "new": base64.b64decode(h["new"])}
                         for h in data["hunks"]]
    else:  # step 4a record: one block
        data["hunks"] = [{"offset": data["offset"], "old": data["old"], "new": data["new"]}]
    return data


# ------------------------------------------------------------------ display

def _size(value: int | None) -> str:
    return "-" if value is None else human_size(value)


def describe(change: dict) -> str:
    target = change["path"] + (f" -> {change['new_path']}" if change["new_path"] else "")
    sizes = ""
    if change["size_before"] is not None or change["size_after"] is not None:
        sizes = f" ({_size(change['size_before'])} -> {_size(change['size_after'])})"
    state = ""
    if change["undone_by"]:
        state = f" [undone by #{change['undone_by']}]"
    elif change["undo"] is None and change["action"] != "undone":
        state = " [no undo]"
    detail = f" - {change['detail']}" if change["detail"] else ""
    return (f"  #{change['number']:<3} {change['ts'][11:19]} {change['action']:<11} {target}{sizes}"
            f" [{change['agent'] or '-'}/{change['tool']}]{detail}{state}")


def changed_files(context: ChampionContext, limit: int = 10) -> list[dict]:
    """CR-6: the files agents changed in this session, newest last: path, action, the agent that changed
    it (``PyDyna/Code``), and whether it was undone. Undo rows themselves are left out."""
    changes = context.audit.session_changes() if context.audit is not None else []
    rows = [{"number": c["number"], "path": c["new_path"] or c["path"], "action": c["action"],
             "agent": c["agent"] or "-", "undone": bool(c["undone_by"])}
            for c in changes if c["action"] != "undone" and c["agent"]]
    return rows[-limit:]


def changes_note(context: ChampionContext, count_before: int) -> str:
    """CR-11: the changes made since ``count_before`` (``audit.change_count()``) as one line for a
    failed specialist's result, so nobody says that nothing was changed; "" when there were none."""
    if context.audit is None:
        return ""
    rows = [c for c in context.audit.session_changes()[count_before:] if c["action"] != "undone"]
    if not rows:
        return ""
    items = []
    for c in rows:
        path = Path(c["new_path"] or c["path"])
        if path.is_relative_to(context.working_directory):
            path = path.relative_to(context.working_directory)
        items.append(f"{c['action']} {path} (by {c['agent'] or '-'})")
    return ("\nChanges made before the failure (they stay; /changes lists them, /undo removes them): "
            + "; ".join(items) + ". Tell the user about them; never say that nothing was created or changed.")


def changes_text(context: ChampionContext) -> str:
    changes = context.audit.session_changes() if context.audit is not None else []
    if not changes:
        return "No changes in this session yet."
    lines = [f"Changes in this session ({len(changes)}), newest first. /undo undoes the last tool call, "
             "/undo N one entry."]
    lines += [describe(c) for c in reversed(changes)]
    return "\n".join(lines)


def turn_summary(context: ChampionContext, count_before: int) -> str | None:
    if context.audit is None:
        return None
    new = context.audit.change_count() - count_before
    return f"  Changed files this turn: {new} (see /changes)" if new > 0 else None


# ------------------------------------------------------------------ undo

def _undo_one(context: ChampionContext, change: dict) -> str:
    undo = change["undo"]
    kind = undo.get("kind")
    if kind == "patch":
        from champion.tools.edit import undo_patch

        size = undo_patch(context, undo["record"])
        target = change["path"]
        record(context, tool="undo", action="undone", path=target, size_before=change["size_after"],
               size_after=size, detail=f"undo of #{change['number']} ({change['tool']})")
        return f"#{change['number']}: {target} restored ({human_size(size)})"
    if kind == "created":
        from champion.tools.edit import remove_created

        remove_created(context, undo["path"], undo["sha256"])
        record(context, tool="undo", action="undone", path=undo["path"], size_before=change["size_after"],
               size_after=None, detail=f"undo of #{change['number']} (created file removed)")
        return f"#{change['number']}: created file {undo['path']} removed"
    if kind == "move":
        source = check_path(context.level, context.working_directory, undo["source"], "edit")
        destination = check_path(context.level, context.working_directory, undo["destination"], "edit")
        if not os.path.lexists(destination):
            raise ToolError(f"#{change['number']}: {destination} no longer exists; cannot move it back")
        if os.path.lexists(source):
            raise ToolError(f"#{change['number']}: {source} exists again; not overwritten")
        os.rename(destination, source)
        record(context, tool="undo", action="undone", path=destination, new_path=source,
               detail=f"undo of #{change['number']} ({change['action']})")
        return f"#{change['number']}: {destination} moved back to {source}"
    if kind == "mkdir":
        folder = check_path(context.level, context.working_directory, undo["path"], "edit")
        try:
            os.rmdir(folder)
        except FileNotFoundError:
            raise ToolError(f"#{change['number']}: {folder} no longer exists") from None
        except OSError:
            raise ToolError(f"#{change['number']}: {folder} is not empty; it was not removed") from None
        record(context, tool="undo", action="undone", path=folder,
               detail=f"undo of #{change['number']} (created folder removed)")
        return f"#{change['number']}: empty folder {folder} removed"
    if kind == "run_folder":  # M3c
        kept = evidence_reference(context, undo["path"])
        if kept:  # T1.5a-MC-W P3 (decision 5): immutable check evidence is never deleted by /undo
            folder = check_path(context.level, context.working_directory, undo["path"], "read")
            record(context, tool="undo", action="undone", path=folder,
                   detail=f"undo of #{change['number']} (run folder kept: evidence of {kept})")
            return f"#{change['number']}: run folder {folder} kept - evidence of {kept}; nothing removed"
        folder = _run_folder_unchanged(context, undo)
        import shutil

        shutil.rmtree(folder)
        record(context, tool="undo", action="undone", path=folder,
               detail=f"undo of #{change['number']} (script run folder removed)")
        return f"#{change['number']}: run folder {folder} removed ({len(undo['files'])} file(s))"
    raise ToolError(f"#{change['number']} cannot be undone")


def evidence_reference(context: ChampionContext, path: str) -> str:
    """T1.5a-MC-W P3: what references this run folder as evidence ('' = nothing): a check run in the check
    history, or a correction recorded with it as source (history or this chat's trace). A history that cannot
    be read keeps the folder (fail safe for evidence)."""
    found: list[str] = []
    memory = getattr(context, "memory", None)
    if memory is not None and getattr(memory, "checks", None) is not None:
        try:
            found += memory.checks.referencing(path)
        except Exception as exc:  # noqa: BLE001
            memory.problem(f"check history: {type(exc).__name__}: {exc}")
            return "a check run (the check history could not be read; kept to be safe)"
    try:
        from champion.specialists.pydyna.model_trace import correction_sources
        found += [f"correction {c}" for c in correction_sources(context, path) if f"correction {c}" not in found]
    except Exception:  # noqa: BLE001 - no trace: nothing more to keep
        pass
    if not found:
        return ""
    runs = [f for f in found if f.startswith("check run")]
    return ", ".join(runs + [f for f in found if f not in runs][:3])


def _run_folder_unchanged(context: ChampionContext, undo: dict) -> Path:
    """M3c: the run folder, if it holds exactly the files the run left (same SHA-256); else raise."""
    import hashlib

    folder = check_path(context.level, context.working_directory, undo["path"], "edit")
    if not folder.is_dir() or os.path.islink(folder):
        raise ToolError(f"{folder} no longer exists")
    found = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or (not path.is_file() and not path.is_dir()):
            raise ToolError(f"{folder} now holds {path.name}, which is not a plain file; not removed")
        if path.is_file():
            found[str(path.relative_to(folder))] = hashlib.sha256(path.read_bytes()).hexdigest()
    expected = dict(undo["files"])
    if found != expected:
        changed = sorted(k for k in set(found) | set(expected) if found.get(k) != expected.get(k))
        raise ToolError(f"{folder} changed after the run ({', '.join(changed[:5])}); not removed")
    return folder


def _check_one(context: ChampionContext, change: dict) -> None:
    """Raise if undoing ``change`` now would overwrite newer work (nothing is changed)."""
    undo = change["undo"]
    kind = undo.get("kind")
    if kind == "patch":
        from champion.tools.edit import undo_patch

        undo_patch(context, undo["record"], apply=False)
    elif kind == "created":
        from champion.tools.edit import remove_created

        remove_created(context, undo["path"], undo["sha256"], apply=False)
    elif kind == "move":
        source = check_path(context.level, context.working_directory, undo["source"], "edit")
        destination = check_path(context.level, context.working_directory, undo["destination"], "edit")
        if not os.path.lexists(destination):
            raise ToolError(f"{destination} no longer exists; cannot move it back")
        if os.path.lexists(source):
            raise ToolError(f"{source} exists again; not overwritten")
    elif kind == "mkdir":
        folder = check_path(context.level, context.working_directory, undo["path"], "edit")
        if not os.path.isdir(folder):
            raise ToolError(f"{folder} no longer exists")
    elif kind == "run_folder" and not evidence_reference(context, undo["path"]):  # M3c; kept evidence: P3
        _run_folder_unchanged(context, undo)


def undo(context: ChampionContext, number: int | None = None) -> str:
    """Undo entry ``number``, or the last tool call's changes. Returns a report; raises on refusal."""
    if context.audit is None:
        raise ToolError("no change list in this session")
    if not context.level.allows("edit"):
        raise PolicyDenied(f"access level {context.level.name} ({context.level.label}) does not allow "
                           "editing; switch with /level 1.2 (or give the folder edit access with /access) to undo")
    try:
        changes = context.audit.session_changes(strict=True)  # CR-18: never undo from a stale list
    except AuditBusy as exc:
        raise ToolError(f"{exc}; nothing was undone, try /undo again") from None
    if not changes:
        raise ToolError("no changes in this session to undo")
    if number is not None:
        chosen = [c for c in changes if c["number"] == number]
        if not chosen:
            raise ToolError(f"there is no change #{number} in this session")
        if chosen[0]["action"] == "undone":
            raise ToolError(f"#{number} is itself an undo")
    else:
        last = next((c for c in reversed(changes) if c["action"] != "undone" and not c["undone_by"]), None)
        if last is None:
            raise ToolError("nothing left to undo in this session")
        chosen = [c for c in changes if last["group_id"] and c["group_id"] == last["group_id"]] or [last]
        chosen = list(reversed(chosen))
    blocked = [c for c in chosen if c["undo"] is None]
    if blocked:
        raise ToolError(f"#{blocked[0]['number']} ({blocked[0]['action']} by {blocked[0]['tool']}) cannot be "
                        "undone; only changes by the file tools (file_edit, file_create, file_write, "
                        "change_set_apply, files_organize) and script runs (M3c) can")
    done = [c for c in chosen if c["undone_by"]]
    if done:
        raise ToolError(f"#{done[0]['number']} was already undone by #{done[0]['undone_by']}")
    if len(chosen) > 1:  # a group (files_organize, change set): check every entry before undoing any
        for change in chosen:
            try:
                _check_one(context, change)
            except (ToolError, PolicyDenied, OSError) as exc:
                return (f"Undo refused, nothing was undone (the group has {len(chosen)} entries):\n"
                        f"  #{change['number']}: NOT undone - {exc}")
    reports = []
    for change in chosen:
        try:
            reports.append(_undo_one(context, change))
        except (ToolError, PolicyDenied, OSError) as exc:
            reports.append(f"#{change['number']}: NOT undone - {exc}")
            break
        try:
            context.audit.mark_undone(change["id"], context.audit.change_count())
        except AuditBusy as exc:  # CR-18: the file is back; the list could not be updated
            reports.append(f"#{change['number']}: undone on disk, but not marked in the change list: {exc}")
            break
    return "Undo:\n" + "\n".join(f"  {r}" for r in reports)
