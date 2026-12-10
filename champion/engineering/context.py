"""Engineering context dimensions (platform review 9 Dec 2026, requirement 7).

Each dimension is independent; any may be unknown. Unknown is left out, never guessed: a value is set only
when Champion knows it (from trusted code or the user), and records are compared only on the dimensions both
have. The keys are fixed here so every store and every specialist uses the same names; adding a key is a
reviewed change of this file.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

CONTEXT_KEYS = (
    "domain",          # e.g. crash, nvh, durability, thermal
    "analysis_type",   # e.g. explicit transient, implicit static, modal
    "load_case",       # e.g. a regulation or internal load case name
    "solver",          # e.g. LS-DYNA
    "solver_version",
    "preprocessor",    # e.g. ANSA, PyDyna
    "postprocessor",   # e.g. META, DPF
    "program",
    "release",
    "variant",
    "iteration",       # model iteration within a release (user, 9 Dec 2026); owner / scope are not context
)
MAX_VALUE_CHARS = 200


class ContextError(ValueError):
    pass


def clean_context(values: Mapping[str, Any] | None) -> dict[str, str]:
    """The known, non-empty dimensions of ``values`` as short strings; an unknown key is an error."""
    clean: dict[str, str] = {}
    for key, value in (values or {}).items():
        if key not in CONTEXT_KEYS:
            raise ContextError(f"unknown context dimension {key!r} (known: {', '.join(CONTEXT_KEYS)})")
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ContextError(f"context {key} must be text (got {type(value).__name__})")
        text = str(value).strip()
        if len(text) > MAX_VALUE_CHARS:
            raise ContextError(f"context {key} is longer than {MAX_VALUE_CHARS} characters")
        clean[key] = text
    return clean


def compatible(a: Mapping[str, str], b: Mapping[str, str]) -> bool:
    """True when no dimension known in both differs (the context guard of docs/tracks/memory.md)."""
    return all(a[key] == b[key] for key in a.keys() & b.keys())


# D-MC6 (T1.5a-MC, user 9 Dec 2026): context of a model, only from trusted sources - the user's own words and
# the path conventions the user configured - never guessed by the model. What cannot be established is said.
ASK_KEYS = ("program", "release", "variant", "iteration")  # asked for when missing
TEXT_LABELS = {"program": "program(?:me)?", "release": "release", "variant": "variant",
               "iteration": "iteration", "load_case": r"load[ -]?case"}
_VALUE = r"(?P<value>[A-Za-z0-9][\w.\-]*)"


def _from_text(text: str) -> list[tuple[str, str, str]]:
    """(key, value, source) from the user's message: "release R06", "variant: base", "iteration=3". Without ':'
    or '=' the value must contain a digit ("the release of ..." is not a value)."""
    found = []
    for key, label in TEXT_LABELS.items():
        for match in re.finditer(rf"(?i)\b{label}(?P<sep>\s*[:=]\s*|\s+){_VALUE}", text or ""):
            value = match.group("value").rstrip(".-")
            if value and (match.group("sep").strip() or any(ch.isdigit() for ch in value)):
                found.append((key, value, "your request"))
    return found


def pattern_problems(patterns: Any) -> list[str]:
    """Problems of configured path patterns (regular expressions whose named groups are context keys)."""
    if not isinstance(patterns, list) or not all(isinstance(p, str) and p for p in patterns):
        return ["must be a list of regular expressions"]
    problems = []
    for i, pattern in enumerate(patterns, 1):
        try:
            groups = set(re.compile(pattern).groupindex)
        except re.error as exc:
            problems.append(f"pattern {i} is not a valid regular expression ({exc})")
            continue
        if not groups:
            problems.append(f"pattern {i} has no named group (for example (?P<release>R\\d+))")
        problems += [f"pattern {i}: unknown context dimension {g!r}" for g in sorted(groups - set(CONTEXT_KEYS))]
    return problems


def _from_path(path: str, patterns: Iterable[str]) -> list[tuple[str, str, str]]:
    found = []
    for i, pattern in enumerate(patterns, 1):
        match = re.search(pattern, path or "")
        if match:
            found += [(key, value, f"path pattern {i}") for key, value in match.groupdict().items() if value]
    return found


def infer_context(path: str, text: str, patterns: Iterable[str] = (),
                  extra: Iterable[tuple[str, str, str]] = ()) -> dict:
    """{"values", "sources", "conflicts", "missing"}: a dimension is set only when every trusted source that
    names it gives the same value (case-insensitive); different values are a conflict and leave it unset.

    Sources: the user's words, the configured path conventions (a list, so one per project layout; none is
    assumed), and ``extra`` (key, value, source) from other trusted providers - later a context the user
    confirmed for the same model fingerprint (Memory Stage B4) or verified model metadata (Vehicle Model T6).
    A provider gives only values it can show the source of; no source outranks another silently."""
    candidates: dict[str, list[tuple[str, str]]] = {}
    for key, value, source in _from_text(text) + _from_path(path, list(patterns)) + list(extra):
        if key in CONTEXT_KEYS and len(value) <= MAX_VALUE_CHARS:
            candidates.setdefault(key, []).append((value, source))
    values, sources, conflicts = {}, {}, {}
    for key, found in candidates.items():
        distinct = {v.casefold() for v, _ in found}
        if len(distinct) == 1:
            values[key] = found[0][0]
            sources[key] = ", ".join(dict.fromkeys(s for _, s in found))
        else:
            conflicts[key] = [f"{v} ({s})" for v, s in dict.fromkeys(found)]
    return {"values": values, "sources": sources, "conflicts": conflicts,
            "missing": [k for k in ASK_KEYS if k not in values and k not in conflicts]}


def describe_context(found: Mapping[str, Any]) -> list[str]:
    """Champion's lines about the model context (copied by the agent; it asks for what is missing)."""
    known = ", ".join(f"{k} {v} (from {found['sources'][k]})" for k, v in found["values"].items()) or "none"
    lines = [f"Model context (Champion): {known}"]
    for key, options in found["conflicts"].items():
        lines.append(f"Model context CONFLICT: {key} is {' or '.join(options)} - ask the user which one")
    if found["missing"]:
        lines.append(f"Model context NOT ESTABLISHED: {', '.join(found['missing'])} - ask the user; never guess")
    return lines
