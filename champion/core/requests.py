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
    context.result_notices = {}  # CR-24.10: trusted, current-turn evidence only
    context.turn_refused, context.turn_stop = {}, ""  # CR-24.4: per turn
    context.turn_specialist_calls = context.turn_tokens = context.turn_model_calls = 0
    context.turn_number = getattr(context, "turn_number", 0) + 1  # CR-24.11: for the answer record
    context.turn_run_folders = []
    if not confirming or not getattr(context, "task_id", ""):
        import uuid

        context.task_id = uuid.uuid4().hex[:16]
    if not confirming:
        context.task_request = text
        context.task_runs = []  # CR-23.6: a new task starts a new count
        context.task_script = None  # CR-24.9: keep the existing script only for confirmations
        context.preview_cache, context.task_previews = {}, []  # CR-24.12: previews are kept for the task
    return confirming


def routing_request(context) -> str:
    """CR-24.10: match a confirmation using the original task, without rewriting its words.

    This only selects a specialist; it grants no approval and resets no security/run limit.
    The reviewer still receives request_words(), including the current confirmation.
    """
    words = getattr(context, "user_request", "") or ""
    task = getattr(context, "task_request", "") or ""
    return task if task and is_confirmation(words) else words


def confirmation_note(context) -> str:
    """CR-24.9/24.10: on a confirmation, a Champion note (not the user's words) that the earlier task was
    confirmed, with the script this task already has, so it is run or repaired instead of written again.
    It grants nothing: the review, the prompt and the run limit apply as before. '' otherwise."""
    words = getattr(context, "user_request", "") or ""
    task = getattr(context, "task_request", "") or ""
    if not task or task.strip() == words.strip() or not is_confirmation(words):
        return ""
    note = f"\n\n[Champion note, not typed by the user: the user confirmed this earlier request with: {words!r}."
    previews = list(dict.fromkeys(getattr(context, "task_previews", None) or []))
    if previews:  # CR-24.12 (AM5 round 3: the confirmed turn previewed again)
        note += (f" Already previewed in this task (same file and keyword: Champion returns the earlier preview): "
                 f"{'; '.join(previews[:12])}.")
    runs = getattr(context, "task_runs", None) or []
    if runs:
        note += f" Script runs already made in this task: {len(runs)}."
    script = getattr(context, "task_script", None)
    if script:
        note += (f" This task already has the script {script['path']} (SHA-256 {script['sha256']}). Run it again "
                 "or repair it with file_edit (expected_sha256 above); do not write a new script and do not repeat "
                 "the previews or lookups made for it.")
    return note + "]"


def remember_result_notices(context, key: str, lines: list[str]) -> None:
    """Application-owned producers only. Never derive these notices from an LLM answer or script JSON."""
    notices = getattr(context, "result_notices", None)
    if notices is None:
        context.result_notices = notices = {}
    notices[key] = tuple(lines)


def enforce_result_notices(context, answer: str) -> str:
    """Final rendering boundary: no LLM is called after this authoritative, exact notice block."""
    lines = list(dict.fromkeys(line for block in (getattr(context, "result_notices", None) or {}).values()
                               for line in block))
    if not lines:
        return answer
    return answer.rstrip() + "\n\nChampion's mandatory result notices (application-generated; authoritative):\n" + "\n".join(lines)


def request_words(context) -> str:
    """The user's words of this turn, with the confirmed earlier request when the message is a confirmation."""
    words = getattr(context, "user_request", "") or ""
    task = getattr(context, "task_request", "") or ""
    if not task or task.strip() == words.strip():
        return words
    return (f"{words}\n\n[This message confirms the user's earlier request in this conversation, which is, word "
            f"for word:]\n{task}")
