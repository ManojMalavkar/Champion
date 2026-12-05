"""CR-20: a tool name the model wrote with junk after it is put right before the SDK looks it up.

Linux 5 Dec 2026 (atlas/gpt-oss-120b, PyDyna/DPF-Post): the model called ``find_dpf_operatorsริม``; the SDK
stopped the specialist with ModelBehaviorError "Tool find_dpf_operatorsริม not found in agent". gpt-oss also
leaks its channel markers (``name<|channel|>commentary``). Only one repair: when the name is not one of the
agent's tools, its leading ``[A-Za-z0-9_-]`` part is, and the rest is not part of a name. Anything else
(another real word, an unknown tool) is left as it is, so the SDK still refuses it.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from agents.models.interface import Model

LOG = logging.getLogger("champion.tool_names")
LEADING_NAME = re.compile(r"[A-Za-z0-9_-]+")


def repaired_name(name: str, known: set[str]) -> str | None:
    """The known tool ``name`` stands for, or None (already right, or nothing safe to repair)."""
    if not isinstance(name, str) or name in known:
        return None
    lead = LEADING_NAME.match(name)
    if lead is None or lead.group(0) not in known:
        return None
    rest = name[lead.end():]
    if rest and rest[0].isascii() and (rest[0].isalnum() or rest[0] in "_-"):
        return None  # cannot happen with the regex; kept for clarity
    return lead.group(0)


def repair_tool_calls(output: list, known: set[str]) -> list[tuple[str, str]]:
    """Rename function calls in a model response in place; returns (old, new) pairs."""
    changed = []
    for item in output or []:
        if getattr(item, "type", None) != "function_call":
            continue
        new = repaired_name(getattr(item, "name", None), known)
        if new is not None:
            changed.append((item.name, new))
            item.name = new
    return changed


def _names(tools: list, handoffs: list) -> set[str]:
    names = {getattr(tool, "name", None) for tool in tools or []}
    names |= {getattr(handoff, "tool_name", None) for handoff in handoffs or []}
    return {name for name in names if isinstance(name, str)}


class ToolNameRepair(Model):
    """Wraps a model; every response gets ``repair_tool_calls`` with the tools of that call."""

    def __init__(self, inner: Model) -> None:
        self.inner = inner
        self.repairs: list[tuple[str, str]] = []

    def __getattr__(self, name: str) -> Any:  # .model and other attributes of the wrapped model
        return getattr(self.inner, name)

    async def get_response(self, system_instructions, input, model_settings, tools, output_schema, handoffs,
                           tracing, **kwargs):
        response = await self.inner.get_response(system_instructions, input, model_settings, tools,
                                                 output_schema, handoffs, tracing, **kwargs)
        changed = repair_tool_calls(response.output, _names(tools, handoffs))
        for old, new in changed:
            LOG.warning("model called %r; repaired to the tool %r (CR-20)", old, new)
        self.repairs.extend(changed)
        return response

    def stream_response(self, *args, **kwargs):
        return self.inner.stream_response(*args, **kwargs)

    async def close(self) -> None:
        await self.inner.close()

    def get_retry_advice(self, request):
        return self.inner.get_retry_advice(request)

    async def _cleanup_on_run_end(self, owner: object) -> None:
        await self.inner._cleanup_on_run_end(owner)
