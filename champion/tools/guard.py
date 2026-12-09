"""Tool guard: the common path every Champion tool runs through.

``run_guarded`` wraps the real work of a tool:

1. look up the tool's policy entry (no entry -> blocked: deny by default);
2. check the access level allows the right the tool needs;
3. run the work in a thread (file access must not block the event loop);
4. turn ``PolicyDenied`` into ``BLOCKED: <reason>`` and ``ToolError`` (and an
   unexpected ``OSError``) into ``ERROR: <reason>`` so the model gets a clear
   message instead of a crash;
5. cap the text to ``execution.max_output_chars``;
6. write one audit row;
7. M6: with memory on, record the call in the request's runtime state (L0,
   with the audit row ID) and note the paths and IDs of the arguments (L1).

``run_guarded_async`` is the same path for work that is itself async, such as
a specialist agent called as a tool (step 3).

``requires(right)`` is used as ``is_enabled`` of a ``function_tool``: a tool
that needs a right the current level does not give is not even offered to
the model. The check inside ``run_guarded`` still runs, because ``is_enabled``
is only about what the model sees, not a security boundary.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

from agents import RunContextWrapper

from champion.storage.audit import AuditBusy
from champion.core.context import ChampionContext
from champion.policy.scope import PolicyDenied
from champion.policy.tool_policy import rule_for


class ToolError(Exception):
    """The tool could not do its work (bad argument, missing file ...). Safe to show."""


def requires(right: str) -> Callable[[RunContextWrapper[ChampionContext], Any], bool]:
    def is_enabled(ctx: RunContextWrapper[ChampionContext], agent: Any) -> bool:
        return ctx.context.level.allows(right)
    return is_enabled


def cap_output(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    note = f"\n[output cut at {limit} of {len(text)} characters]"
    return text[: max(0, limit - len(note))] + note


REPEAT_STOP = 3  # CR-24.4 (also in champion.core.limits)


def repeat_key(context, agent: str, tool: str, arguments: dict) -> str:
    """CR-24.4: what makes two calls "the same": agent, tool, arguments and the size and time of every file named
    in them (a fixed script is a new call). Empty when the check is off."""
    import json
    import os

    if not context.config.get("orchestration.prevent_repeated_action") or not hasattr(context, "turn_refused"):
        return ""
    stats = []
    work = str(getattr(context, "working_directory", "") or "")
    for value in arguments.values() if isinstance(arguments, dict) else ():
        for item in (value if isinstance(value, list) else [value]):
            if isinstance(item, str) and ("/" in item or item.endswith(".py")) and len(item) < 4096:
                path = item.split("=", 1)[-1]
                try:
                    st = os.stat(os.path.join(work, os.path.expanduser(path)))
                    stats.append(f"{path}:{st.st_size}:{st.st_mtime_ns}")
                except (OSError, ValueError):
                    stats.append(f"{path}:-")
    try:
        text = json.dumps(arguments, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = repr(arguments)
    level = getattr(getattr(context, "level", None), "describe", lambda: "")()  # a new grant is a change too
    return "|".join([agent, tool, text, level, *stats])


async def run_guarded(ctx: RunContextWrapper[ChampionContext], tool: str, arguments: dict,
                      action: Callable[[], str]) -> str:
    """Guard a blocking action; it runs in a thread so the event loop stays free."""
    return await run_guarded_async(ctx, tool, arguments, lambda: asyncio.to_thread(action))


async def run_guarded_async(ctx: RunContextWrapper[ChampionContext], tool: str, arguments: dict,
                            action: Callable[[], Awaitable[Any]]) -> str:
    context = ctx.context
    started = time.monotonic()
    decision, reason = "allow", ""
    transient = False  # CR-24.4: an audit-lock wait may succeed on the next call
    agent_name = getattr(getattr(ctx, "agent", None), "name", "") or ""
    key = repeat_key(context, agent_name, tool, arguments)
    seen = getattr(context, "turn_refused", {}).get(key) if key else None
    try:
        if seen is not None:  # CR-24.4: the same refused call again, nothing changed
            seen["count"] += 1
            if seen["count"] >= REPEAT_STOP:
                from champion.core.limits import stop

                stop(context, f"{tool} was called {seen['count']} times with the same arguments and was refused each "
                              f"time ({seen['first'][:200]})")
            raise PolicyDenied(f"STOPPED: this exact {tool} call was refused before in this turn and nothing has "
                               f"changed since ({seen['first'][:200]}); repeating it cannot succeed. Change the call "
                               "or report the problem")
        rule = rule_for(tool)
        if rule.right in ("read", "edit") and not context.level.allows(rule.right):
            raise PolicyDenied(f"access level {context.level.name} ({context.level.label}) "
                               f"does not allow {rule.right} tools")
        if context.audit is not None:  # CR-18: never act without being able to write its audit row
            try:
                context.audit.writable()
            except AuditBusy as exc:
                transient = True
                raise ToolError(f"not run: {exc}; nothing was done") from None
        text = str(await action())
        if text.startswith("ERROR:"):  # the work reported its own error (e.g. a failed specialist)
            decision, reason = "error", text[len("ERROR:"):].strip()[:500]  # CR-11: room for the reason
    except PolicyDenied as exc:
        decision, reason = "block", str(exc)
        text = f"BLOCKED: {exc}"
    except ToolError as exc:
        decision, reason = "error", str(exc)
        text = f"ERROR: {exc}"
    except AuditBusy as exc:  # CR-18: the work ran, but a change row could not be written
        transient = True
        decision, reason = "error", str(exc)
        text = (f"ERROR: {exc}. The action may have run, but its change is not in the change list "
                "(/changes, /undo); check the files yourself")
    except OSError as exc:  # disk full, permission denied ... (step 4a write tools)
        reason = exc.strerror or exc.__class__.__name__
        decision, text = "error", f"ERROR: {reason}"
    if seen is not None and text.startswith("BLOCKED: STOPPED: "):
        text, reason = text[len("BLOCKED: "):], "repeat of a refused call (CR-24.4)"
    elif (key and seen is None and not transient and not text.startswith("ERROR: specialist ")  # CR-22 counts those
          and (decision in ("block", "error") or text.startswith("Not run:"))):
        refused = getattr(context, "turn_refused", None)
        if refused is not None:
            refused[key] = {"count": 1, "first": text.split("\n", 1)[0]}
    text = cap_output(text, context.config.get("execution.max_output_chars"))
    agent = getattr(getattr(ctx, "agent", None), "name", "") or ""
    audit_id = None
    if context.audit is not None:
        try:
            audit_id = context.audit.record(tool=tool, arguments=arguments, access_level=context.level.name,
                                            decision=decision, reason=reason, result_chars=len(text),
                                            seconds=time.monotonic() - started, agent=agent)
        except AuditBusy as exc:  # CR-18: the result stays; the missing row is said
            text += f"\nWARNING: the audit row of this call was not written: {exc}"
    memory = getattr(context, "memory", None)
    if memory is not None:  # never changes the result; memory problems are kept in memory.problems
        memory.tool_call(tool=tool, arguments=arguments, decision=decision, result=text, reason=reason,
                         audit_id=audit_id, agent=agent)
    return text
