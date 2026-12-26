"""T1.5a-MC traceability without memory (user, 10 Dec 2026): within one chat, each model-check run knows the
earlier run of the same check script on the same model (recheck_of) and the corrections applied to that model
in between; both go into the run's run.json "trace" (the run folder is the evidence, memory on or off).

Kept in memory only for the life of the chat (keyed weakly by the context); the check history (memory on)
keeps the same links across chats (run_links).
"""

from __future__ import annotations

import weakref
from pathlib import Path
from typing import Any

_TRACES: dict[int, dict] = {}  # id(context) -> trace; ChampionContext is an unhashable dataclass


def _trace(context: Any) -> dict:
    key = id(context)
    if key not in _TRACES:
        try:
            weakref.finalize(context, _TRACES.pop, key, None)  # removed with the context (no id reuse)
        except TypeError:  # cannot be weakly referenced: no trace, never an error
            return {"runs": [], "corrections": []}
        _TRACES[key] = {"runs": [], "corrections": []}
    return _TRACES[key]


def note_correction(context: Any, root: str, ref: str) -> None:
    """An applied correction (change number, file, new SHA-256) of the model with this root deck."""
    _trace(context)["corrections"].append({"root": str(root), "ref": str(ref)})


def note_run(context: Any, root: str, script: str, run_folder: str) -> dict:
    """Register a check run; returns its trace: the earlier run of the same script name on the same root in
    this chat (or None) and the corrections of that model applied since then."""
    trace = _trace(context)
    name = Path(script).name
    previous = next((r for r in reversed(trace["runs"]) if r["root"] == str(root) and r["script"] == name), None)
    since = previous["corrections_seen"] if previous else 0
    corrections = [c["ref"] for c in trace["corrections"][since:] if c["root"] == str(root)]
    trace["runs"].append({"root": str(root), "script": name, "run_folder": str(run_folder),
                          "corrections_seen": len(trace["corrections"])})
    return {"recheck_of": previous["run_folder"] if previous else None, "corrections_since": corrections}


def engineering_request(context: Any) -> str:
    """The engineering request being worked on: CR-24.2 ``task_request`` (kept when the message only confirms
    it, e.g. "yes"), else the message itself. Same rule as the script library's requirement (T1.5a-F)."""
    return (getattr(context, "task_request", "") or getattr(context, "user_request", "") or "").strip()


def context_words(context: Any) -> str:
    """Text the model context is read from: the request, plus the latest message when it differs (an answer to
    Champion's question, e.g. "release R07")."""
    request = engineering_request(context)
    latest = (getattr(context, "user_request", "") or "").strip()
    return request if latest in ("", request) else f"{request}\n{latest}"



def correction_sources(context: Any, folder: str) -> list[str]:
    """T1.5a-MC-W P3: correction ids of this chat whose source check is ``folder``."""
    import json
    import os

    real, found = os.path.realpath(str(folder)), []
    for c in _trace(context)["corrections"]:
        try:
            record = json.loads(c["ref"])
        except (ValueError, TypeError):
            continue
        source = record.get("source_run_folder") if isinstance(record, dict) else None
        if source and os.path.realpath(source) == real:
            found.append(record["correction_id"])
    return found
