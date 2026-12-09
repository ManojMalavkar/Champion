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
