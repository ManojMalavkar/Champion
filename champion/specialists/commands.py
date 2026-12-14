"""CR-23.8: slash commands registered by specialists (/accept, /library, ...), shared by the chat and the TUI.

A command is typed by the user at the terminal; it is never a model tool, so no agent can accept a script or
change the library. Every call writes one audit row (agent "user"); a handler that breaks gives its error as
text and changes nothing more.
"""

from __future__ import annotations

from typing import Any

from champion.specialists.base import SpecialistCommand, walk_specs


def specialist_commands(specs) -> dict[str, SpecialistCommand]:
    """The commands of the enabled specialists and their members; the first registration of a name wins."""
    found: dict[str, SpecialistCommand] = {}
    for spec in specs or ():
        for item in walk_specs(spec):
            for command in getattr(item, "commands", ()) or ():
                found.setdefault(command.name, command)
    return found


def run_command(command: SpecialistCommand, context: Any, argument: str) -> str:
    argument = (argument or "").strip()
    try:
        text = str(command.handler(context, argument))
        decision = "block" if text.startswith(("Not accepted", "Refused", "Not done")) else "allow"
    except Exception as exc:  # noqa: BLE001 - a broken handler never ends the chat
        text, decision = f"{command.name} failed: {type(exc).__name__}: {str(exc)[:300]}", "error"
    audit = getattr(context, "audit", None)
    if audit is not None:
        level = getattr(getattr(context, "level", None), "name", "")
        audit.record(tool=command.name, arguments={"argument": argument[:300]}, access_level=level,
                     decision=decision, reason=text.split("\n", 1)[0][:300], agent="user")
    return text


def help_lines(specs) -> list[str]:
    return [f"  {c.usage:<38} {c.description}" for c in specialist_commands(specs).values()]
