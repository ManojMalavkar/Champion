"""T1.5a-MC-W F9 (user approval 31 Dec 2026): model files the user names, resolved safely.

Linux run #84 (31 Dec 2026): the user named PHASE4_V2_MASTER_MATERIAL_FILE_V2.key without a folder, then asked
"edit that file and remove path because all files we are calling from local folder". CR-23.7 registered only
names starting with "/" or "~" (and "./x.key" as "/x.key"), so no model was registered and model_edit refused.

Rules:

* a reference is an absolute (``/``), home (``~``), relative (``./``, ``../``, ``dir/x.k``) or bare (``x.k``) file
  name with a model suffix (``policy.models.MODEL_SUFFIXES``); ``x.key.asc`` is not a model reference;
* a relative or bare name is resolved against the working folder only - never searched elsewhere, never guessed;
* the file must exist and be a regular file; symbolic links are resolved to the canonical real path and the
  access check (``scope.check_path``, read) is made on that real path, so a link cannot reach a folder the user
  has not authorized;
* only a resolved canonical path is registered as model context; the user's original text is kept with it
  (``context.model_references``) and every resolution is audited (tool ``model_context``).
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from champion.policy.models import MODEL_SUFFIXES
from champion.policy.scope import PolicyDenied, check_path

_SUFFIXES = "|".join(s.lstrip(".") for s in MODEL_SUFFIXES)
REFERENCE = re.compile(rf"(?i)(?<![\w.+\-/~])((?:~|\.{{1,2}}/|/)?[\w.+\-/~]*\w\.(?:{_SUFFIXES}))(?![\w\-+/]|\.\w)")
REGISTERED, NOT_FOUND, NOT_READABLE, NOT_FILE = "registered", "not found", "not readable", "not a regular file"


@dataclass(frozen=True)
class Resolution:
    original: str          # the user's text
    path: str | None       # the canonical real path (registered) or None
    status: str            # registered | not found | not readable | not a regular file
    reason: str = ""
    via_link: bool = False


def references(text: str) -> list[str]:
    """Model file references in the user's words, in order, each once."""
    found: list[str] = []
    for match in REFERENCE.finditer(text or ""):
        name = match.group(1).rstrip(".")
        if name not in found:
            found.append(name)
    return found


def resolve(context, original: str) -> Resolution:
    work = Path(str(getattr(context, "working_directory", ".")))
    expanded = os.path.expanduser(original)
    candidate = Path(os.path.normpath(expanded if os.path.isabs(expanded) else work / expanded))
    try:
        info = os.lstat(candidate)
    except OSError:
        where = "" if os.path.isabs(expanded) else f" in the working folder {work}"
        return Resolution(original, None, NOT_FOUND, f"{candidate} does not exist{where}")
    real = Path(os.path.realpath(candidate))
    via_link = stat.S_ISLNK(info.st_mode) or str(real) != str(candidate)
    try:
        real_info = os.stat(real)
    except OSError:
        return Resolution(original, None, NOT_FOUND, f"{candidate} is a link to {real}, which does not exist", via_link)
    if not stat.S_ISREG(real_info.st_mode):
        return Resolution(original, None, NOT_FILE, f"{real} is not a regular file", via_link)
    try:
        check_path(context.level, work, str(real), "read")  # on the real path: a link cannot widen access
    except PolicyDenied as exc:
        return Resolution(original, None, NOT_READABLE, str(exc), via_link)
    return Resolution(original, str(real), REGISTERED, "", via_link)


def register(context, text: str) -> list[Resolution]:
    """Resolve every reference in ``text``; register the canonical paths (newest last, at most ``keep``)."""
    results = [resolve(context, name) for name in references(text)]
    recent = getattr(context, "recent_model_files", None)
    known = getattr(context, "model_references", None)
    for item in results:
        if item.path and recent is not None:
            if item.path in recent:
                recent.remove(item.path)
            recent.append(item.path)
            if known is not None:
                known[item.path] = item.original
        audit = getattr(context, "audit", None)
        if audit is not None:
            audit.record(tool="model_context", arguments={"original": item.original, "path": item.path or ""},
                         access_level=context.level.name, decision="allow" if item.path else "deny",
                         reason=f"F9: {item.status}" + (f": {item.reason}" if item.reason else "")
                         + (" (via a symbolic link)" if item.via_link else ""), agent="Champion")
    return results


def describe(results: list[Resolution]) -> list[str]:
    lines = []
    for item in results:
        if item.path:
            if item.path != item.original:
                lines.append(f"the user named \"{item.original}\" = {item.path}"
                             + (" (real path of a symbolic link)" if item.via_link else ""))
        else:
            lines.append(f"the user named \"{item.original}\", which Champion did NOT register as a model: "
                         f"{item.status} ({item.reason}); ask the user for the correct file - never guess or "
                         "search for another path")
    return lines
