"""Engineering model files (T1.5a-MC4; user decision D-MC2, 9 Dec 2026).

Every change to an engineering model file needs the user's explicit approval, whatever its size: the
``edit.approval_*`` thresholds do not apply to model files, and there is no setting that turns this off. The
change tools ask through the existing approval (``execution.approval.ask``) and keep the change list, audit and
/undo; this module only says which paths are model files:

* a file whose name ends in .k, .key, .dyn or .inc (LS-DYNA keyword files: root decks and includes);
* a folder that contains one (moving, copying into or changing a folder of a model changes the model). A folder
  with more than ``MAX_SCAN`` entries is treated as containing one (Champion cannot tell quickly, so it asks).

Champion's own run folders are written by trusted code and are not changes of the user's model.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

MODEL_SUFFIXES = (".k", ".key", ".dyn", ".inc")
MAX_SCAN = 5000


def is_model_file(path: str | os.PathLike) -> bool:
    return Path(path).suffix.lower() in MODEL_SUFFIXES


def folder_has_model(folder: str | os.PathLike) -> bool:
    """True when the folder (not followed through links) contains a model file, or is too big to tell."""
    seen, stack = 0, [str(folder)]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    seen += 1
                    if seen > MAX_SCAN:
                        return True
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif is_model_file(entry.name):
                        return True
        except OSError:
            continue
    return False


def model_paths(paths: Iterable[str | os.PathLike]) -> list[str]:
    """The paths of ``paths`` that are model files or folders containing one."""
    found = []
    for path in paths:
        text = str(path)
        if is_model_file(text) or (os.path.isdir(text) and not os.path.islink(text) and folder_has_model(text)):
            found.append(text)
    return found


def shell_model_writes(command: str, reads: list, writes: list) -> list[str]:
    """The model paths a checked shell command changes (command_policy: writes and reads as checked).

    A written path that is a model file counts. A written folder counts by what lands in it: the name of each
    other operand (``cp x.k dir/`` writes dir/x.k; ``mv model dir/`` moves a folder with a model); a written
    folder of ``tar`` (extraction can overwrite anything in it), ``mv`` (the folder itself may be the one
    moved or renamed) and ``chmod`` counts when it contains a model."""
    found = []
    for path in writes:
        text = str(path)
        if is_model_file(text):
            found.append(text)
            continue
        if not os.path.isdir(text) or os.path.islink(text):
            continue
        if command in ("tar", "mv", "chmod"):
            if folder_has_model(text):
                found.append(text)
            continue
        for other in [*reads, *writes]:
            other = str(other)
            if other == text:
                continue
            if is_model_file(os.path.basename(other.rstrip("/"))) or (
                    os.path.isdir(other) and not os.path.islink(other) and folder_has_model(other)):
                found.append(os.path.join(text, os.path.basename(other.rstrip("/"))))
    return list(dict.fromkeys(found))


def model_reason(paths: Iterable[str | os.PathLike]) -> str | None:
    """The approval reason when a change touches a model, or None."""
    found = model_paths(paths)
    if not found:
        return None
    names = ", ".join(Path(p).name or p for p in found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")
    return f"changes an engineering model ({names}); every model change needs your approval"


# --- T1.5a-MC-W P1 (F8): an existing model file changes only through model_edit ---------------------------------
# Enforced in Champion's own write path (tools/edit.py prepare_*, tools/shell.py), not in agent instructions.
# ``model_edit`` (specialists/pydyna/model_edit.py) runs the core file_edit inside ``model_edit_scope``; a
# ContextVar keeps that permission to the one call (parallel tool calls run in their own copied context).
import contextvars  # noqa: E402
from contextlib import contextmanager  # noqa: E402

_MODEL_EDIT = contextvars.ContextVar("champion_model_edit", default=False)
_TREE_CACHE: dict[tuple, dict[str, str]] = {}


@contextmanager
def model_edit_scope():
    """The only place where generic edit code may change a model file (model_edit uses it)."""
    token = _MODEL_EDIT.set(True)
    try:
        yield
    finally:
        _MODEL_EDIT.reset(token)


def in_model_edit() -> bool:
    return bool(_MODEL_EDIT.get())


def registered_files(context) -> dict[str, str]:
    """{file of the include tree of a model the user named: its root deck}; empty when no model was named."""
    roots = tuple(getattr(context, "recent_model_files", None) or ())
    if not roots:
        return {}
    key = []
    for root in roots:
        try:
            st = os.stat(root)
            key.append((root, st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((root, 0, 0))
    key = (str(getattr(context, "working_directory", "")), tuple(key))
    if key not in _TREE_CACHE:
        try:
            from champion.specialists.pydyna.model_edit import tree_files

            _TREE_CACHE.clear()
            _TREE_CACHE[key] = tree_files(context)[0]
        except Exception:  # noqa: BLE001 - no tree known: the extension rule still applies
            return {}
    return _TREE_CACHE[key]


def protected_root(context, path: str | os.PathLike) -> str | None:
    """'' for a model file by extension, its root deck for an include of a named model, None otherwise."""
    text = os.path.realpath(str(path))
    root = registered_files(context).get(text) if context is not None else None
    if root is not None:
        return root
    return "" if is_model_file(text) else None


def model_write_problem(context, path: str | os.PathLike, action: str = "changes") -> str | None:
    """Why a generic tool must not change ``path`` (an engineering-model file outside model_edit), or None."""
    if in_model_edit():
        return None
    root = protected_root(context, path)
    if root is None:
        return None
    member = f" (part of the include tree of {root})" if root and root != os.path.realpath(str(path)) else ""
    return (f"{path} is an engineering-model file{member}; generic tools never {action} model files. Model "
            "corrections go through pydyna_agent (model_edit: controlled diff, approval, correction record, /undo)")


def include_note(context, paths: Iterable[str | os.PathLike]) -> str:
    """For moves, renames and deletes: the *INCLUDE relationships they break (shown in the approval)."""
    files = registered_files(context)
    hits = []
    for path in paths:
        real = os.path.realpath(str(path))
        root = files.get(real)
        if root and root != real:
            hits.append(f"{Path(real).name} is an *INCLUDE of {root}")
        elif root:
            hits.append(f"{Path(real).name} is the root deck of a named model (its relative *INCLUDE paths change)")
    return ("; ".join(hits[:3]) + "; this breaks the model's include relationships") if hits else ""


# --- T1.5a-MC-W P1 (F7, decision 2): no model contents for the main assistant, Linux and Code specialists -------
_NO_MODEL_READS = contextvars.ContextVar("champion_no_model_reads", default="")
CONTENT_COMMANDS = frozenset({"head", "tail", "grep", "cut", "sort", "uniq", "diff"})  # print file contents


@contextmanager
def model_reads_blocked(who: str):
    token = _NO_MODEL_READS.set(who)
    try:
        yield
    finally:
        _NO_MODEL_READS.reset(token)


def _in_run_folder(context, real: str) -> bool:
    try:
        runs = os.path.realpath(os.path.join(str(context.working_directory),
                                             context.config.get("execution.scripts.runs_folder") or "champion_runs"))
    except Exception:  # noqa: BLE001
        return False
    return real.startswith(runs.rstrip(os.sep) + os.sep)


def model_read_problem(context, path: str | os.PathLike) -> str | None:
    """Why the current agent must not read ``path`` (a model file, or an include of a named model), or None."""
    who = _NO_MODEL_READS.get()
    if not who:
        return None
    real = os.path.realpath(os.path.join(str(getattr(context, "working_directory", ".")), os.path.expanduser(str(path))))
    if protected_root(context, real) is None or _in_run_folder(context, real):
        return None
    return (f"{who} does not read engineering-model contents ({Path(real).name}); model inspection goes through "
            "pydyna_agent (model_files, model_preview, checked model scripts). Listing and metadata (ls, stat, "
            "find, file_hash) stay available; solver logs (.message, d3hsp, messag) are readable")


def skip_model_file(context, path: str | os.PathLike) -> bool:
    return model_read_problem(context, path) is not None
