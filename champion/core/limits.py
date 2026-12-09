"""CR-24.4 (AM5 round 1, Linux 9 Dec 2026: after a refused run the orchestrator sent the task to another
sub-agent, which explored for 29 model calls and 410499 tokens until the model server failed): per-turn limits.

* ``orchestration.max_specialist_calls`` (default 12): specialist and sub-agent calls per user message.
* ``orchestration.max_turn_tokens`` (default 300000): model tokens per user message (all agents).
* ``orchestration.prevent_repeated_action`` (default true): a tool call that was refused (BLOCKED, ERROR, "Not run")
  is not run again unchanged in the same turn; the third identical call ends the turn.

When a limit is reached, ``context.turn_stop`` gets the reason; every agent then ends its run with that text, so
the user sees exactly which limit stopped the turn. These limits are separate from the script-run limit
(``execution.scripts.max_runs_per_task``, CR-23.6).
"""

from __future__ import annotations

REPEAT_STOP = 3  # the third identical refused call ends the turn
STOP_HEADER = "Champion stopped this turn"


class TurnLimitReached(Exception):
    """Raised inside a nested run when the turn's token limit is reached; the message is shown to the user."""


def stop(context, reason: str) -> str:
    """Record the stop reason (the first one wins) and return the stop text."""
    if not getattr(context, "turn_stop", ""):
        context.turn_stop = (f"{STOP_HEADER}: {reason}. Nothing more was run or asked in this turn; the tool lines "
                             "above show what was done. Ask again with a narrower request, or raise the limit in "
                             "config.yaml.")
    return context.turn_stop


def count_model_call(context, response) -> None:
    usage = getattr(response, "usage", None)
    context.turn_model_calls = getattr(context, "turn_model_calls", 0) + 1
    context.turn_tokens = getattr(context, "turn_tokens", 0) + int(getattr(usage, "total_tokens", 0) or 0)


def token_limit(context) -> int:
    return int(context.config.get("orchestration.max_turn_tokens") or 0)


def check_tokens(context) -> None:
    """Before a nested model call: raise TurnLimitReached when the turn's tokens are used up."""
    limit = token_limit(context)
    if limit and getattr(context, "turn_tokens", 0) >= limit:
        raise TurnLimitReached(stop(context, f"the limit of {limit} model tokens per request was reached "
                                             f"({context.turn_tokens} used, orchestration.max_turn_tokens)"))


def check_specialist_call(context, name: str) -> str | None:
    """Count one specialist / sub-agent call; the stop text when a limit is reached, else None."""
    if getattr(context, "turn_stop", ""):
        return context.turn_stop
    context.turn_specialist_calls = getattr(context, "turn_specialist_calls", 0) + 1
    limit = int(context.config.get("orchestration.max_specialist_calls") or 0)
    if limit and context.turn_specialist_calls > limit:
        return stop(context, f"the limit of {limit} specialist calls per request was reached (call of {name} "
                             "refused, orchestration.max_specialist_calls)")
    tokens = token_limit(context)
    if tokens and getattr(context, "turn_tokens", 0) >= tokens:
        return stop(context, f"the limit of {tokens} model tokens per request was reached ({context.turn_tokens} "
                             "used, orchestration.max_turn_tokens)")
    return None
