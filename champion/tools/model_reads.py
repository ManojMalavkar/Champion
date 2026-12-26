"""T1.5a-MC-W P1 (F7, decision 2): file tools of the main assistant, the Linux specialist and the Code specialist
run without access to engineering-model contents (``policy.models.model_reads_blocked``). The tool keeps its
name, arguments and description; Champion's core read, grep and shell code refuse model files for it."""

from __future__ import annotations

import dataclasses
from typing import Any, Iterable

READ_TOOLS = frozenset({"filesystem_read", "filesystem_grep", "shell_run", "shell_pipeline"})


def no_model_reads(tool: Any, who: str) -> Any:
    if getattr(tool, "name", "") not in READ_TOOLS:
        return tool
    inner = tool.on_invoke_tool

    async def on_invoke_tool(ctx, raw: str):
        from champion.policy.models import model_reads_blocked

        with model_reads_blocked(who):
            return await inner(ctx, raw)

    return dataclasses.replace(tool, on_invoke_tool=on_invoke_tool)


def without_model_reads(tools: Iterable[Any], who: str) -> tuple:
    return tuple(no_model_reads(tool, who) for tool in tools)
