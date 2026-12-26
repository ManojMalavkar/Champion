"""Run hooks: watch what the agent does while it runs.

``RunHooks`` methods are called by the SDK around every tool call (and agent
start/end, model calls). ``ToolEventRecorder`` records each tool call and can
report it live through ``on_event``. The chat prints these events and the
TUI (fast demo step 6) will show them.

A specialist runs as a nested run (``Agent.as_tool``), which has its own
hooks. ``SpecialistHooks`` forwards the nested tool calls to the recorder of
the current turn, found on the run context (``ChampionContext.recorder``), so
the user sees what the specialist does, not only that it was called.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from agents import RunHooks

PREVIEW_CHARS = 200


@dataclass
class ToolEvent:
    phase: str  # "start" or "end"
    agent: str
    tool: str
    arguments: str  # JSON text the model sent
    result_preview: str = ""
    result_chars: int = 0
    seconds: float = 0.0  # run time, without the approval wait
    approval_seconds: float = 0.0  # T1.5a-MC-W P5 (F6): time the user took at approval prompts in this call


def _approval_seconds(context: Any) -> float:
    inner = getattr(context, "context", None)
    value = getattr(inner, "approval_seconds", 0.0)
    return float(value) if isinstance(value, (int, float)) else 0.0


class ToolEventRecorder(RunHooks):
    def __init__(self, on_event: Callable[[ToolEvent], None] | None = None) -> None:
        self.events: list[ToolEvent] = []  # finished calls only
        self._on_event = on_event
        self._started: dict[str, float] = {}
        self._waited: dict[str, float] = {}

    @staticmethod
    def _call_info(context: Any) -> tuple[str, str]:
        # For function tools the SDK passes a ToolContext with the call id and arguments.
        call_id = getattr(context, "tool_call_id", None) or str(id(context))
        arguments = getattr(context, "tool_arguments", None) or "{}"
        return call_id, arguments

    async def on_llm_end(self, context, agent, response) -> None:  # CR-24.4: the orchestrator's own calls
        from champion.core.limits import count_model_call

        inner = getattr(context, "context", None)
        if inner is not None and hasattr(inner, "turn_tokens"):
            count_model_call(inner, response)

    async def on_tool_start(self, context, agent, tool) -> None:
        call_id, arguments = self._call_info(context)
        self._started[call_id] = time.monotonic()
        self._waited[call_id] = _approval_seconds(context)
        if self._on_event:
            self._on_event(ToolEvent("start", agent.name, tool.name, arguments))

    async def on_tool_end(self, context, agent, tool, result) -> None:
        call_id, arguments = self._call_info(context)
        seconds = time.monotonic() - self._started.pop(call_id, time.monotonic())
        waited = max(0.0, _approval_seconds(context) - self._waited.pop(call_id, _approval_seconds(context)))
        text = str(result)
        event = ToolEvent("end", agent.name, tool.name, arguments, result_preview=text[:PREVIEW_CHARS],
                          result_chars=len(text), seconds=max(0.0, seconds - waited), approval_seconds=waited)
        self.events.append(event)
        if self._on_event:
            self._on_event(event)


    def direct_call(self, agent: str, tool: str, arguments: str) -> None:
        """CR-15: Champion runs a tool itself (no model): the start line as for any call."""
        if self._on_event:
            self._on_event(ToolEvent("start", agent, tool, arguments))

    def direct_result(self, agent: str, tool: str, arguments: str, text: str, seconds: float) -> None:
        event = ToolEvent("end", agent, tool, arguments,
                          result_preview=text[:PREVIEW_CHARS], result_chars=len(text), seconds=seconds)
        self.events.append(event)
        if self._on_event:
            self._on_event(event)


class SpecialistHooks(RunHooks):
    """Hooks of a specialist's nested run: pass tool calls on to the turn's recorder; CR-24.4: count the model's
    tokens and stop before a model call when the turn's token limit is used up."""

    async def on_llm_start(self, context, agent, system_prompt, input_items) -> None:
        from champion.core.limits import check_tokens

        inner = getattr(context, "context", None)
        if inner is not None and getattr(inner, "config", None) is not None:
            check_tokens(inner)

    async def on_llm_end(self, context, agent, response) -> None:
        from champion.core.limits import count_model_call

        inner = getattr(context, "context", None)
        if inner is not None and hasattr(inner, "turn_tokens"):
            count_model_call(inner, response)

    @staticmethod
    def _recorder(context: Any) -> ToolEventRecorder | None:
        recorder = getattr(getattr(context, "context", None), "recorder", None)
        return recorder if isinstance(recorder, ToolEventRecorder) else None

    async def on_tool_start(self, context, agent, tool) -> None:
        recorder = self._recorder(context)
        if recorder:
            await recorder.on_tool_start(context, agent, tool)

    async def on_tool_end(self, context, agent, tool, result) -> None:
        recorder = self._recorder(context)
        if recorder:
            await recorder.on_tool_end(context, agent, tool, result)


# CR-24.9: descriptive evidence only. Never compact checked results, file hashes/edits,
# approval decisions, script errors or model_files. General engineering tools stay available.
COMPACT_EVIDENCE = frozenset({"lookup_keyword", "keyword_fields", "search_keyword", "lookup_api",
                              "search_pydyna_api", "model_preview"})


def compact_model_input(data):
    """Bound retransmission of older descriptive outputs; keep the newest two in full.

    Operate on copies of request items, not session/audit evidence. Tool-call/output pairs,
    instructions and user messages are never removed. A marked excerpt is not complete evidence;
    the agent can request a targeted field/preview again when needed.
    """
    from agents.run_config import ModelInputData

    items = data.model_data.input
    names = {item.get("call_id"): item.get("name") for item in items
             if isinstance(item, dict) and item.get("type") == "function_call"}
    eligible = [i for i, item in enumerate(items) if isinstance(item, dict)
                and item.get("type") == "function_call_output"
                and names.get(item.get("call_id")) in COMPACT_EVIDENCE]
    aged = set(eligible[:-2])
    result = []
    for i, item in enumerate(items):
        output = item.get("output") if isinstance(item, dict) else None
        if (i in aged and isinstance(output, str) and len(output) > 1200
                and not output.lstrip().startswith(("ERROR:", "BLOCKED:", "STOPPED:", "Not run:"))):
            text = (output[:1000] + "\n[Champion: older descriptive output excerpted for context efficiency; "
                    "not complete evidence. Use a targeted keyword_fields/lookup/preview if more is needed.]")
            result.append({**item, "output": text})
        else:
            result.append(item)
    return ModelInputData(input=result, instructions=data.model_data.instructions)
