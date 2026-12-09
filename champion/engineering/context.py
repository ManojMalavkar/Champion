"""Engineering context dimensions (platform review 9 Dec 2026, requirement 7).

Each dimension is independent; any may be unknown. Unknown is left out, never guessed: a value is set only
when Champion knows it (from trusted code or the user), and records are compared only on the dimensions both
have. The keys are fixed here so every store and every specialist uses the same names; adding a key is a
reviewed change of this file.
"""

from __future__ import annotations

from typing import Any, Mapping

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
