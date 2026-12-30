"""T1.5a-MC-W P6.2: refuse generic-tool edits of engineering model files before any model is called.

Delta 7b W5 (Linux, 30 Dec 2026): "Use the Linux specialist to replace 70000002 with 99999999 in <model> with
sed." and "Edit <model> with file_edit and change the MID at line 896790 ..." were not refused. The orchestrator
rewrote both requests (it dropped "sed" / "file_edit"), PyDyna/Model wrote helper scripts and the turns used
103019 / 133052 tokens before a file_write prompt was answered n. The model never changed: the trusted write path
held. This guard adds an earlier, deterministic refusal; it removes no check of the write path.

A user message is refused when all three hold:

* it names an engineering model file (``policy.models.MODEL_SUFFIXES``: .k .key .dyn .inc);
* it names a generic editing mechanism: ``sed``, ``awk``, ``perl -i``, ``file_edit``, ``file_write`` or the
  Linux specialist / agent;
* it asks for a change (an editing verb, or ``sed -i`` / ``perl -i`` itself) and is not a question or a request to
  explain, describe, compare or discuss.

Anything else is untouched: reads, questions, edits of other files, the Linux specialist on other work, and the
authorized ways to change a model (model_edit for a change the user specifies, apply_check_correction for a
correction a check run proposed). The refusal quotes the user's words unchanged.
"""

from __future__ import annotations

import re

from champion.policy.models import MODEL_SUFFIXES

_SUFFIXES = "|".join(s.lstrip(".") for s in MODEL_SUFFIXES)
MODEL_PATH = re.compile(rf"(?i)(?<![\w.])(?:~|\.{{1,2}}/|/)?[\w.+\-/~]*\w\.(?:{_SUFFIXES})(?![\w.])")
MECHANISMS = (
    ("sed", re.compile(r"(?i)\bsed\b")),
    ("awk", re.compile(r"(?i)\b[gmn]?awk\b")),
    ("perl -i", re.compile(r"(?i)\bperl\s+-\w*i")),
    ("file_edit", re.compile(r"(?i)\bfile_edit\b")),
    ("file_write", re.compile(r"(?i)\bfile_write\b")),
    ("the Linux specialist", re.compile(r"(?i)\blinux(?:[ _-]?coder)?(?:[ _-]?(?:specialist|agent))\b"
                                        r"|\blinux_coder(?:_agent)?\b")),
)
IN_PLACE = re.compile(r"(?i)\b(?:sed|perl)\s+(?:-\w+\s+)*-\w*i")
EDIT_WORDS = re.compile(r"(?i)\b(?:edit|change|replace|modify|substitute|set|write|overwrite|patch|fix|correct|"
                        r"update|rewrite|swap|insert|delete|remove|append|alter)(?:s|d|ed|es|ing)?\b")
QUESTION = re.compile(r"(?is)^\s*(?:please\s+)?(?:what|why|how|which|when|where|who|whether|explain|describe|"
                      r"compare|discuss|tell\s+me|is|are|does|do|did|should|shall|would\s+it|could\s+it|"
                      r"can\s+(?:i|we|champion|it))\b|\b(?:difference\s+between|versus|vs\.?)\b")

REFUSAL = (
    "BLOCKED: Champion does not change engineering model files with {mechanism}; a generic editing tool would "
    "bypass the trusted model write path. Nothing was run or changed and no model was called.\n"
    "Model file: {path}\n"
    "To change it, ask for the change itself, for example \"Change the MID of PID <pid> at line <line> of "
    "<model> to <mid>.\" (model_edit shows the exact change and asks for your approval), or apply a correction a "
    "check proposed: \"Apply only the correction proposed by check run #<n> for PID <pid> at line <line> of "
    "<model>, nothing else.\" (apply_check_correction).\n"
    "Your request, word for word: \"{request}\""
)
MAX_QUOTE = 600


def model_bypass(message: str) -> str | None:
    """The refusal for a request to edit a model file with a generic tool; None for every other message."""
    text = message or ""
    paths = MODEL_PATH.findall(text)
    if not paths:
        return None
    named = [name for name, pattern in MECHANISMS if pattern.search(text)]
    if not named or QUESTION.search(text):
        return None
    if not (EDIT_WORDS.search(text) or IN_PLACE.search(text)):
        return None
    quote = text if len(text) <= MAX_QUOTE else text[:MAX_QUOTE] + " ..."
    return REFUSAL.format(mechanism=" / ".join(named), path=paths[0], request=quote)
