"""Slash command registry (2 Dec 2026): one list used by the suggestion box above the input, the
welcome card and sending a message that starts with a command.

The commands are controls for core state; the TUI keeps no copy of it. The Working/Base source
(core request CR-T9-4, ``ModelContext``) and the HPC job lookup (track T2) are not in the core yet,
so /model, /base_model and /jobid say what is missing and change nothing. When those pieces land,
only the handlers here change. Later commands (/compare, /agents, /memory, /logs, /session) are added
as more ``SlashCommand`` entries.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class SlashCommand:
    name: str
    description: str
    handler: Callable[[Any, str], None]  # (app, the text after the name)
    in_card: bool = False  # listed on the welcome card


MISSING_SOURCE = "the Working/Base source in the core (CR-T9-4, ModelContext)"
MISSING_JOBS = "the HPC job lookup (track T2)"


def not_available(what: str, needs: str, argument: str) -> str:
    text = f"{what}: not available yet, needs {needs}."
    if argument:
        text += f' "{argument}" was not used.'
    return text + " Nothing was changed."


def set_working(app: Any, argument: str) -> None:
    app.command_note(not_available("Set Working", MISSING_SOURCE, argument))


def set_base(app: Any, argument: str) -> None:
    app.command_note(not_available("Set Base", MISSING_SOURCE, argument))


def select_job(app: Any, argument: str) -> None:
    app.command_note(not_available("Select Working Job", f"{MISSING_JOBS} and {MISSING_SOURCE}", argument))


def open_tab(tab: str) -> Callable[[Any, str], None]:
    def handler(app: Any, argument: str) -> None:
        app.show_tab(tab)
    return handler


REGISTRY: tuple[SlashCommand, ...] = (
    SlashCommand("/model", "Set Working model or location", set_working, in_card=True),
    SlashCommand("/base_model", "Set Base model or location", set_base, in_card=True),
    SlashCommand("/jobid", "Select Working HPC JobID", select_job, in_card=True),
    SlashCommand("/paths", "Open Paths & Access", open_tab("paths")),
    SlashCommand("/jobs", "Open HPC Jobs", open_tab("hpc")),
    SlashCommand("/changes", "Open Modified Files", open_tab("files")),
)


def specialist_slash_commands(runtime: Any) -> tuple[SlashCommand, ...]:
    """CR-23.8: the commands the enabled specialists register (/accept, /library), run on the core."""
    from champion.specialists.commands import run_command, specialist_commands

    def make(command):
        def handler(app: Any, argument: str) -> None:
            app.specialist_note(run_command(command, app.runtime.context, argument))
        return handler
    found = specialist_commands(getattr(runtime, "specialists", ()))
    return tuple(SlashCommand(c.name, c.description, make(c)) for c in found.values())


def find(name: str) -> SlashCommand | None:
    return next((command for command in REGISTRY if command.name == name.lower()), None)


def parse(text: str) -> tuple[SlashCommand, str] | None:
    """(command, argument) for a one-line input that starts with a registered command, else None."""
    stripped = text.strip()
    if not stripped.startswith("/") or "\n" in stripped:
        return None
    name, _, argument = stripped.partition(" ")
    command = find(name)
    return (command, argument.strip()) if command is not None else None


def suggestions(text: str) -> list[SlashCommand]:
    """The commands whose name starts with ``text``, while ``text`` is a bare command word ("/", "/j")."""
    if not text.startswith("/") or any(char.isspace() for char in text):
        return []
    return [command for command in REGISTRY if command.name.startswith(text.lower())]
