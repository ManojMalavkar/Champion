"""CR-24.2 (AM5 round 1, Linux 9 Dec 2026): a short confirmation keeps the task it confirms.

The user said "sorry somthing typo, I wanted to say yes" after a mistyped approval. The specialists and the
script reviewer only had these words, so the reviewer compared the materials script with "yes" and the
orchestrator rewrote the task for another sub-agent. Now:

* ``begin_turn`` keeps ``context.task_request`` (the request being worked on) when the message is a short
  confirmation and there is an earlier request; any other message starts a new task (and a new count of script
  runs, CR-23.6).
* ``request_words`` is what the specialists and the reviewer get: the user's words of this turn, plus - for a
  confirmation - the earlier request word for word, marked as such.

A confirmation never overrides a reviewer refusal: refusals are kept per (tool, script SHA-256, task) for the
session (``context.review_refusals``) and the same script for the same task is refused again without a new review.
"""

from __future__ import annotations

import re

CONFIRM_MAX_WORDS = 20
_START = re.compile(r"(?i)^\W*(?:(?:sorry|oops|ah|oh|well)\W+)*(?:y|yes|yeah|yep|yup|sure|ok|okay|go ahead|go on|"
                    r"proceed|continue|do it|run it|confirm(?:ed)?|approved?|correct|right|please do|please|"
                    r"that'?s (?:right|fine|ok|okay|correct))\b")
_MEANT = re.compile(r"(?i)\b(?:meant|wanted|want|wished)\s+to\s+(?:say|type|answer|press)\s+(?:yes|y)\b|"
                    r"\btypo\b.*\b(?:yes|y)\b")
_FILE = re.compile(r"(?:^|\s)[~/]\S*\.\w+")


def is_confirmation(text: str) -> bool:
    """A short yes-like message without a file name (\"yes\", \"ok go ahead\", \"sorry, typo - I meant yes\")."""
    words = text.split()
    if not words or len(words) > CONFIRM_MAX_WORDS or _FILE.search(text):
        return False
    return bool(_START.search(text) or _MEANT.search(text))


def begin_turn(context, text: str) -> bool:
    """Set the turn's request fields; True when the message confirms the earlier task."""
    earlier = getattr(context, "task_request", "") or ""
    confirming = bool(earlier) and is_confirmation(text)
    context.user_request = text
    context.turn_refused, context.turn_stop = {}, ""  # CR-24.4: per turn
    context.turn_specialist_calls = context.turn_tokens = context.turn_model_calls = 0
    if not confirming:
        context.task_request = text
        context.task_runs = []  # CR-23.6: a new task starts a new count
    return confirming


def request_words(context) -> str:
    """The user's words of this turn, with the confirmed earlier request when the message is a confirmation."""
    words = getattr(context, "user_request", "") or ""
    task = getattr(context, "task_request", "") or ""
    if not task or task.strip() == words.strip():
        return words
    return (f"{words}\n\n[This message confirms the user's earlier request in this conversation, which is, word "
            f"for word:]\n{task}")
