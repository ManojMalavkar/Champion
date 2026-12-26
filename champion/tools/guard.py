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


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def schema_problems(schema, raw: str, limit: int = 3) -> list[str]:
    """CR-24.12: why ``raw`` does not fit a tool's JSON schema (required, type, enum, extra keys), as field paths
    only. A small subset of JSON Schema - enough to name the usual mistake (e.g. edits.0.operation: missing)."""
    import json

    if not isinstance(schema, dict):
        return []
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return ["the arguments are not valid JSON"]
    defs, out = schema.get("$defs") or {}, []

    def nullable(node) -> bool:
        if not isinstance(node, dict):
            return True
        if "$ref" in node:
            return nullable(defs.get(node["$ref"].rsplit("/", 1)[-1], {}))
        kind = node.get("type")
        return ("default" in node or kind == "null" or (isinstance(kind, list) and "null" in kind)
                or any(isinstance(o, dict) and o.get("type") == "null"
                       for o in node.get("anyOf") or node.get("oneOf") or ()))

    def fits(node, item, where) -> bool:
        before = len(out)
        walk(node, item, where)
        ok = len(out) == before
        del out[before:]
        return ok

    def walk(node, item, where):
        if len(out) >= limit or not isinstance(node, dict):
            return
        if "$ref" in node:
            return walk(defs.get(node["$ref"].rsplit("/", 1)[-1], {}), item, where)
        options = node.get("anyOf") or node.get("oneOf")
        if options:
            if not any(fits(o, item, where) for o in options):
                real = [o for o in options if o.get("type") != "null"]
                if len(real) == 1:
                    walk(real[0], item, where)
                else:
                    out.append(f"{where or 'arguments'}: does not match any allowed form")
            return
        kind = node.get("type")
        kinds = kind if isinstance(kind, list) else [kind] if kind else []
        if kinds:
            number = isinstance(item, (int, float)) and not isinstance(item, bool)
            if not any((k == "integer" and isinstance(item, int) and not isinstance(item, bool)) or
                       (k == "number" and number) or (k in _TYPES and isinstance(item, _TYPES[k])) for k in kinds):
                out.append(f"{where or 'arguments'}: must be {' or '.join(kinds)}")
                return
        if "enum" in node and item not in node["enum"]:
            out.append(f"{where}: must be one of {', '.join(map(str, node['enum']))[:200]}")
        if isinstance(item, dict):
            props = node.get("properties") or {}
            for key in node.get("required") or ():  # strict schemas list optional (nullable) keys as required
                if key not in item and not nullable(props.get(key)):
                    out.append(f"{where + '.' if where else ''}{key}: missing")
            if node.get("additionalProperties") is False:
                for key in item:
                    if key not in props:
                        out.append(f"{where + '.' if where else ''}{key}: not a parameter")
            for key, sub in props.items():
                if key in item:
                    walk(sub, item[key], f"{where + '.' if where else ''}{key}")
        elif isinstance(item, list) and isinstance(node.get("items"), dict):
            for i, element in enumerate(item[:50]):
                walk(node["items"], element, f"{where}.{i}")

    walk(schema, value, "")
    return out[:limit]


def tool_error_formatter(args) -> str | None:
    """CR-24.12 (AM5 round 3: two identical file_edit calls with an edit missing "operation" got the SDK's bare
    "An error occurred while running the tool.", no audit row and no repeat stop): RunConfig.tool_error_formatter.
    Arguments the tool's schema rejects (or a tool that raised) give the reason, one audit row (decision error)
    and the CR-24.4 repeat rule: the same failing call again is not retried and the third ends the turn. A call
    with other arguments, or naming a file that changed, is a new call. Nothing else changes."""
    import hashlib

    if getattr(args, "kind", "") != "tool_exception":
        return None
    ctx = args.run_context
    context = getattr(ctx, "context", None)
    if context is None or not hasattr(context, "config"):
        return None
    tool = args.tool_name or getattr(ctx, "tool_name", "") or "tool"
    raw = str(getattr(ctx, "tool_arguments", "") or "")
    detail = " ".join(str(args.error or "").split())
    invalid = detail.startswith("Invalid JSON input for tool")
    if invalid:  # the SDK hides the details; name the fields and problems (never the values sent)
        tool_obj = next((t for t in getattr(getattr(ctx, "agent", None), "tools", None) or ()
                         if getattr(t, "name", "") == tool), None)
        found = schema_problems(getattr(tool_obj, "params_json_schema", None), raw)
        detail = "; ".join(found) if found else "see the tool description"
    reason = (f"the arguments do not match {tool}'s parameters: {detail[:400]}" if invalid
              else f"{tool} failed: {type(args.error).__name__}: {detail[:300]}")
    agent = getattr(getattr(ctx, "agent", None), "name", "") or ""
    try:
        import json
        parsed = json.loads(raw)
    except ValueError:
        parsed = {"raw_sha256": hashlib.sha256(raw.encode()).hexdigest()}
    key = repeat_key(context, agent, tool, parsed if isinstance(parsed, dict) else {"raw": raw})
    refused = getattr(context, "turn_refused", None)
    seen = refused.get(key) if key and refused is not None else None
    if seen is not None:
        seen["count"] += 1
        text = (f"STOPPED: this exact {tool} call failed before in this turn and nothing has changed since "
                f"({seen['first'][:200]}); repeating it cannot succeed. Change the call or report the problem")
        if seen["count"] >= REPEAT_STOP:
            from champion.core.limits import stop

            stop(context, f"{tool} was called {seen['count']} times with the same arguments and failed each time "
                          f"({seen['first'][:200]})")
    else:
        text = (f"ERROR: {reason}. Nothing was run or changed. Fix the arguments as the tool description says; "
                "the same call fails the same way")
        if key and refused is not None:
            refused[key] = {"count": 1, "first": text}
    audit = getattr(context, "audit", None)
    if audit is not None:
        try:
            audit.record(tool=tool, arguments={"invalid_arguments": invalid, "chars": len(raw)},
                         access_level=getattr(getattr(context, "level", None), "name", ""), decision="error",
                         reason=reason, result_chars=len(text), agent=agent)
        except Exception:  # noqa: BLE001 - the message still reaches the model
            pass
    return text


async def run_guarded(ctx: RunContextWrapper[ChampionContext], tool: str, arguments: dict,
                      action: Callable[[], str]) -> str:
    """Guard a blocking action; it runs in a thread so the event loop stays free."""
    return await run_guarded_async(ctx, tool, arguments, lambda: asyncio.to_thread(action))


async def run_guarded_async(ctx: RunContextWrapper[ChampionContext], tool: str, arguments: dict,
                            action: Callable[[], Awaitable[Any]]) -> str:
    context = ctx.context
    started = time.monotonic()
    waited_before = getattr(context, "approval_seconds", 0.0) or 0.0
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
        elif text.startswith("Not run:"):  # CR-24.13 (AM5 round 4: a reviewer refusal was audited as "allow"
            # with no reason and shown only as "454 chars"): a refusal by Champion's own checks is a block
            decision, reason = "block", " ".join(text.split())[:500]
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
                                            seconds=max(0.0, time.monotonic() - started - (
                                                (getattr(context, "approval_seconds", 0.0) or 0.0) - waited_before)),
                                            agent=agent)
        except AuditBusy as exc:  # CR-18: the result stays; the missing row is said
            text += f"\nWARNING: the audit row of this call was not written: {exc}"
    memory = getattr(context, "memory", None)
    if memory is not None:  # never changes the result; memory problems are kept in memory.problems
        memory.tool_call(tool=tool, arguments=arguments, decision=decision, result=text, reason=reason,
                         audit_id=audit_id, agent=agent)
    return text
