"""T1.5a-MC-W F10 (user approval 31 Dec 2026): safe recovery after a blocked model edit.

Linux run #84 (31 Dec 2026): model_edit refused because no model was registered (missing context). The
orchestrator then re-sent the same edit to PyDyna, then to the Linux specialist (refused by the P1 write guard),
and answered with sed commands that bypass model_edit. Rules:

* every refused model change is recorded for the turn (``context.blocked_edits``) with its kind -
  ``missing_context`` (an input the user can give: the model was not named) or ``policy`` (the change is not
  allowed by that route) - the refusing agent, the tool and the reason;
* after such a block, a later specialist call in the same turn that asks to change a model file is refused
  (the same or another specialist): the turn ends with Champion's recovery answer;
* a final answer that offers shell editing commands for a model file after such a block is replaced by the same
  recovery answer;
* the recovery answer names the refusing agent and reason, says what the user can do (name the file; the
  authorized model_edit workflow) and quotes the user's request word for word. Each decision is audited.

R6 (user approval 1 Jan 2027; Linux f9f10_r3 S2 #30): a third kind, ``precondition`` - a safety check of the change
itself refused it (for example a required file is missing). ``write_gate`` is checked at the model write boundary
(model_edit, which apply_check_correction also uses): after a precondition refusal no tool may change the same
resolved file for the rest of the user turn; dry runs and other files are not affected. The list is reset for every
user message. This module holds only the generic rule; the checks that refuse live with the tools.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

MISSING_CONTEXT, POLICY, PRECONDITION = "missing_context", "policy", "precondition"
TOOL = "blocked_edit_recovery"
EDIT_INTENT = re.compile(r"(?i)\b(?:edit|edits|editing|change|modify|replace|remove|delete|update|rewrite|write|"
                         r"strip|localize|correct|fix|apply|sed|awk|perl)\b")
MODEL_NAME = re.compile(r"(?i)[\w.+\-/~]*\w\.(?:k|key|dyn|inc)(?![\w\-+/]|\.\w)")
SHELL_EDIT = re.compile(r"(?im)(?:^|[\s`$(|;&])(?:sed\s+(?:-|'|\")|awk\s|perl\s+-\w*[ip]|ex\s+-|vi(?:m)?\s+-c|"
                        r"python3?\s+-c|tee\s|truncate\s|dd\s+if=)|>{1,2}\s*[\w.+\-/~]*\.(?:k|key|dyn|inc)\b")


def record(context, kind: str, agent: str, tool: str, path: str, reason: str) -> None:
    blocked = getattr(context, "blocked_edits", None)
    if blocked is not None:
        blocked.append({"kind": kind, "agent": agent, "tool": tool, "path": str(path), "reason": reason})


def _first(context) -> dict | None:
    blocked = getattr(context, "blocked_edits", None) or []
    for kind in (MISSING_CONTEXT, PRECONDITION, POLICY):  # a missing input is the one the user can fix
        for entry in blocked:
            if entry["kind"] == kind:
                return entry
    return None


def recovery_answer(context) -> str:
    entry = _first(context)
    if entry is None:
        return ""
    name = Path(entry["path"]).name
    label = {MISSING_CONTEXT: "missing context (not a policy refusal)",
             PRECONDITION: "precondition refusal: a safety check of the change"}.get(entry["kind"], "policy refusal")
    lines = [f"BLOCKED: Champion did not change {name}.", "",
             f"{entry['agent']} refused {entry['tool']} ({label}): {entry['reason']}.", ""]
    if entry["kind"] == MISSING_CONTEXT:
        work = getattr(context, "working_directory", "")
        lines += ["What you can do: name the model file in your message (its absolute path, a path relative to the "
                  f"working folder {work}, or its file name there), for example \"{name}\". Champion registers that "
                  "file; PyDyna/Model then changes it with model_edit: it shows the exact diff, asks for your "
                  "approval, records the correction and /undo restores it."]
    elif entry["kind"] == PRECONDITION:
        lines += [f"What you can do: fix the problem named above, then ask again. Champion does not change {name} "
                  "again in this request by any tool."]
    else:
        lines += ["What you can do: engineering-model files change only through PyDyna/Model model_edit (exact diff, "
                  "your approval, correction record, /undo). Ask for the change naming the model file; other "
                  "specialists and shell commands are not used for model files."]
    request = getattr(context, "user_request", "")
    if request:
        lines += ["", f"Your request, word for word: \"{request}\""]
    lines += ["", "The refused attempts changed nothing; they are in the audit log. Champion did not retry them."]
    return "\n".join(lines)


def _audit(context, arguments: dict, reason: str) -> None:
    audit = getattr(context, "audit", None)
    if audit is not None:
        audit.record(tool=TOOL, arguments=arguments, access_level=context.level.name, decision="block",
                     reason=f"F10: {reason}", agent="Champion")


def specialist_gate(context, tool_name: str, task: str) -> str | None:
    """The recovery answer when ``task`` asks again to change a model file after a block this turn, else None."""
    blocked = getattr(context, "blocked_edits", None) or []
    if not blocked or not isinstance(task, str) or not EDIT_INTENT.search(task):
        return None
    names = {Path(e["path"]).name for e in blocked}
    if not (MODEL_NAME.search(task) or any(n in task for n in names)):
        return None
    _audit(context, {"specialist": tool_name, "task": task[:500]},
           f"{tool_name} not called: a model edit was refused this turn ({_first(context)['kind']})")
    return recovery_answer(context)


def write_gate(context, path: str) -> str | None:
    """R6: the refusal reason when a precondition refusal of the same resolved file was recorded this turn."""
    real = os.path.realpath(str(path))
    for entry in getattr(context, "blocked_edits", None) or []:
        if entry["kind"] == PRECONDITION and os.path.realpath(entry["path"]) == real:
            reason = (f"{entry['agent']} {entry['tool']} refused a change of {Path(real).name} earlier in this "
                      f"request (precondition): {entry['reason']}")
            _audit(context, {"path": real, "refused_by": entry["tool"]},
                   f"model change refused after a precondition refusal by {entry['tool']} this turn")
            return reason
    return None


def final_answer(context, text: str) -> str:
    """Replace an answer that offers shell edits of a model file after a block with the recovery answer."""
    if not getattr(context, "blocked_edits", None) or not SHELL_EDIT.search(text or ""):
        return text
    if not MODEL_NAME.search(text):
        return text
    _audit(context, {"answer_chars": len(text)}, "answer offered shell commands that bypass model_edit")
    return recovery_answer(context)
