"""How a specialist is described (step 3).

A specialist is a small agent with its own instructions and its own tools
(for example the Linux agent with the shell tool). It is not called by the
user directly: the orchestrator offers each enabled specialist to the model
as one tool, ``<name>_agent``, built with ``Agent.as_tool`` (agents as tools,
no handoffs). The orchestrator keeps control: it sends a task, gets the
specialist's answer back as the tool result, and writes the final reply.

A ``SpecialistSpec`` holds everything needed to build that tool. It contains
no SDK run state, so adding a specialist means writing one spec and
registering it (``registry.register_specialist``); the orchestrator, the
runtime, the chat and later the TUI pick it up without changes.

Step M0 (parallel tracks) adds two things, so a track never edits shared files:

* **Groups:** a spec with ``members`` is a group (for example PyDyna with
  Keyword, Code and DPF-Post). The orchestrator sees one tool for the group;
  the group agent gets each member as its own tool ``<member>_agent``. Groups
  are at most two levels deep: a member cannot have members. Members are
  shown and audited as ``Group/Member`` and switched with
  ``agents.<member>.enabled``.
* **Own config section:** ``config_section`` with ``config_defaults``,
  ``config_validate`` and ``config_path_keys`` is registered with the config
  loader when the spec is registered, so the track's settings live in its own
  package (example values in ``config/examples/<section>.yaml``).

CR-14 adds ``route_patterns``: when the user's message matches one, Champion's first model call of
the turn must call that specialist (Linux 29 Nov 2026: "Show the fields of *MAT_024 ..." was answered
twice from the model's memory without any tool call).

CR-5 adds ``accepts_program_tools``: ``False`` means M2 never attaches a trusted
program (``program_<name>``, ``programs_list``, ``program_run``) to this agent, whatever
a program manifest or a track declares. Only exactly ``True`` accepts (fail closed).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Mapping

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,30}$")


@dataclass(frozen=True)
class DirectAnswer:
    """CR-15: a request Champion answers itself with one of the agent's own tools, no model call.

    ``match(user_message)`` returns the tool arguments (a dict) or None. Champion runs the tool
    (policy, audit and memory as for any call) before any model sees the message, when exactly one
    direct answer of the offered specialists matches; its result is the reply, shown as plain text.
    An empty, ERROR or BLOCKED result, no match or several matches: the models answer as before.
    Linux 29 Nov 2026: the Keyword model chose lookup_keyword and wrote CSV although its rule said
    keyword_fields, and the server ignores tool_choice for atlas/gpt-oss-120b."""
    tool: str
    match: Callable[[str], "dict | None"]
    # T1.4i (Linux 3 Dec 2026: DPF-Core read and checked energies.py before run_dpf_script although its rule
    # said not to): final=True makes the tool's result the reply even when it is ERROR or BLOCKED. For a run
    # tool: going back to the models after a refused or failed run could ask for the approval again.
    final: bool = False


@dataclass(frozen=True)
class SpecialistCommand:
    """CR-23.8: a slash command a specialist registers (for example /accept, /library). Only the user at the
    terminal types it: it is never a model tool. ``handler(context, argument) -> text``; Champion writes one
    audit row (agent \"user\") for every call."""
    name: str  # "/accept"
    usage: str  # "/accept <script_id> <sha8>"
    description: str
    handler: Callable[[Any, str], str]


@dataclass(frozen=True)
class SpecialistSpec:
    name: str  # config key agents.<name>.enabled and tool name <name>_agent, e.g. "linux_coder"
    title: str  # agent name shown in tool lines and the audit log, e.g. "Linux"
    description: str  # tells the orchestrator when to call it (becomes the tool description)
    instructions: str  # the specialist's own system prompt
    tools: tuple[Any, ...] = ()  # FunctionTools; each needs a tool-policy entry
    routing_hints: tuple[str, ...] = ()  # example requests that belong to this specialist
    enabled_by_default: bool = True
    max_turns: int | None = None  # None = orchestration.specialist_max_turns
    extra: dict[str, Any] = field(default_factory=dict, compare=False)  # for later steps (skills, MCP)
    members: tuple["SpecialistSpec", ...] = ()  # M0: sub-agents of a group (one level only)
    commands: tuple[SpecialistCommand, ...] = ()  # CR-23.8: slash commands for the user (chat + TUI)
    config_section: str | None = None  # M0: own top-level config section, e.g. "hpc"
    config_defaults: Mapping[str, Any] = field(default_factory=dict, hash=False)  # every key of that section
    config_validate: Callable[[Mapping[str, Any]], list[str]] | None = field(default=None, compare=False)
    config_path_keys: tuple[str, ...] = ()  # keys of the section resolved against the project folder
    accepts_program_tools: bool = True  # CR-5: False = M2 never attaches trusted program tools to this agent
    # CR-14: regular expressions (re.search on the user's message); a match makes the orchestrator's
    # first model call of that turn call this specialist. Only on a top-level specialist (a group).
    route_patterns: tuple[str, ...] = ()
    # CR-13.1: a successful call of one of these tools ends this agent's turn and its result is the
    # agent's answer byte for byte (the model does not rewrite it). Only the agent's own tools.
    stop_at_tools: tuple[str, ...] = ()
    # CR-15: requests Champion answers itself with one of these tools (see DirectAnswer)
    direct_answers: tuple[DirectAnswer, ...] = ()

    @property
    def tool_name(self) -> str:
        return f"{self.name}_agent"

    @property
    def tool_names(self) -> list[str]:
        return [getattr(tool, "name", repr(tool)) for tool in self.tools]

    @property
    def is_group(self) -> bool:
        return bool(self.members)


def walk_specs(spec: SpecialistSpec) -> Iterator[SpecialistSpec]:
    """The spec and all its members (a group and its sub-agents)."""
    yield spec
    for member in spec.members:
        yield from walk_specs(member)


def all_tools(spec: SpecialistSpec) -> list[Any]:
    """The tools of a spec and of all its members (for is_enabled and routing rules)."""
    return [tool for item in walk_specs(spec) for tool in item.tools]


def all_tool_names(spec: SpecialistSpec) -> list[str]:
    return [getattr(tool, "name", repr(tool)) for tool in all_tools(spec)]
