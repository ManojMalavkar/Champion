"""View model of the TUI (T9.1): what the widgets show, read from the core.

No rules live here. Access rights come from ``ChampionContext.level``
(``policy/access.py``), changes from the audit log, usage from
``ChampionRuntime.total_usage`` and agents from the specialist registry. This
module only counts and names them, so every widget shows the same numbers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

RUNTIME_STATES = ("idle", "thinking", "working", "error")
AGENT_STATES = ("idle", "thinking", "running", "waiting", "completed", "error")
ORCHESTRATOR = "Champion"
RENAMES = ("moved", "renamed", "undone")  # actions whose new_path replaces path


@dataclass
class AgentRow:
    name: str  # name in tool lines: "Champion", "Linux", "PyDyna/Keyword"
    tool: str  # tool name the orchestrator calls ("" for the orchestrator)
    depth: int  # 0 orchestrator, 1 specialist or group, 2 group member
    state: str = "idle"
    activity: str = ""


@dataclass
class ChampionUIState:
    runtime_status: str = "idle"
    working_context: Any = None  # ModelContext after CR-T9-4
    base_context: Any = None
    agents: list[AgentRow] = field(default_factory=list)
    agent_processes: list[Any] = field(default_factory=list)  # process registry after CR-T9-7
    files_affected: int = 0
    read_path_count: int = 0
    edit_path_count: int = 0
    llm_model: str = ""
    total_tokens: int = 0
    audit_warning: str = ""  # CR-18 TUI: shown in the footer while the audit database is busy


AUDIT_UI_WAIT = 0.2  # CR-18 TUI: seconds a refresh waits for a locked audit database (UI thread, every 2 s)


def agent_rows(runtime: Any) -> list[AgentRow]:
    """The orchestrator and every offered specialist and group member (from the registry)."""
    rows = [AgentRow(ORCHESTRATOR, "", 0)]
    for spec in getattr(runtime, "specialists", None) or []:
        rows.append(AgentRow(spec.title, spec.tool_name, 1))
        rows += [AgentRow(f"{spec.title}/{member.title}", member.tool_name, 2) for member in spec.members]
    return rows


def path_counts(level: Any) -> tuple[int, int]:
    """(read paths, edit paths): the working folder and each listed folder. Edit counts as
    read too. "Everything else" is not a path and is not counted."""
    rights = [level.working, *(folder.right for folder in level.folders)]
    return sum(r in ("read", "edit") for r in rights), sum(r == "edit" for r in rights)


def files_affected(audit: Any) -> int:
    """Unique files changed in this session. A rename or move follows the file to its new
    name (one file, not two); a copy adds the new file."""
    if audit is None:
        return 0
    paths: set[str] = set()
    try:  # CR-18 TUI: a short wait; a lock gives the last known list (core CR-18.2)
        changes = audit.session_changes(wait=AUDIT_UI_WAIT)
    except TypeError:  # an audit object without the wait option
        changes = audit.session_changes()
    for change in changes:
        new_path = change.get("new_path")
        if new_path and change["action"] in RENAMES:
            paths.discard(change["path"])
            paths.add(new_path)
        elif new_path and change["action"] == "copied":
            paths.add(new_path)
        else:
            paths.add(change["path"])
    return len(paths)


# ------------------------------------------------------------ live agent states (T9.5)
# A tool event names the caller (``event.agent``) and the tool. A specialist or group member is a
# tool of its parent, so its row is found by (parent, tool); the caller's row is found by name.
FAILED_MARKERS = ("ERROR:", "BLOCKED:", "Not run:")  # CR-24.13: a refusal by Champion's checks


def parent_name(row: AgentRow) -> str:
    return ORCHESTRATOR if row.depth <= 1 else row.name.rsplit("/", 1)[0]


def find_row(agents: list[AgentRow], name: str) -> AgentRow | None:
    name = name or ORCHESTRATOR
    return next((row for row in agents if row.name == name), None)


def callee_row(agents: list[AgentRow], caller: str, tool: str) -> AgentRow | None:
    caller = caller or ORCHESTRATOR
    return next((row for row in agents if row.depth and row.tool == tool and parent_name(row) == caller), None)


def _set(row: AgentRow | None, state: str, activity: str = "") -> None:
    if row is not None:
        row.state, row.activity = state, activity


def start_turn(agents: list[AgentRow]) -> None:
    """A new request: every agent idle, Champion thinking."""
    for row in agents:
        _set(row, "idle")
    _set(find_row(agents, ORCHESTRATOR), "thinking", "thinking")


def apply_event(agents: list[AgentRow], event: Any) -> None:
    """Start: the caller runs the tool, a called specialist runs. End: the specialist is completed
    (error when its result starts with ERROR: or BLOCKED:), the caller goes back to thinking."""
    caller, callee = find_row(agents, event.agent), callee_row(agents, event.agent, event.tool)
    if event.phase == "start":
        _set(caller, "running", f"running {event.tool}")
        _set(callee, "running", "running")
        return
    failed = str(getattr(event, "result_preview", "")).startswith(FAILED_MARKERS)
    _set(callee, "error" if failed else "completed", "error" if failed else "completed")
    if caller is not None and caller.depth == 0:
        _set(caller, "thinking", "thinking")
    elif caller is not None:
        _set(caller, "running", "running")


def mark_waiting(agents: list[AgentRow], agent: str) -> None:
    """An approval dialog is open for a command of ``agent``."""
    _set(find_row(agents, agent), "waiting", "waiting for approval")


def approval_done(agents: list[AgentRow], agent: str) -> None:
    row = find_row(agents, agent)
    if row is not None and row.state == "waiting":
        _set(row, "running", "running")


def finish_turn(agents: list[AgentRow], outcome: str) -> None:
    """The request ended: Champion completed (or error); a row left running or waiting gets the
    same end (error, or stopped back to idle on Ctrl+C)."""
    end = {"error": "error", "stopped": "idle"}.get(outcome, "completed")
    for row in agents:
        if row.depth == 0 or row.state in ("thinking", "running", "waiting"):
            _set(row, end, "" if end == "idle" else end)


def build_state(runtime: Any, status: str = "idle", previous: ChampionUIState | None = None) -> ChampionUIState:
    context = runtime.context
    read, edit = path_counts(context.level)
    state = ChampionUIState(
        runtime_status=status,
        agents=agent_rows(runtime),
        files_affected=files_affected(context.audit),
        read_path_count=read,
        edit_path_count=edit,
        llm_model=str(runtime.config.get("llm.model_id")),
        total_tokens=runtime.total_usage.total_tokens,
    )
    take = getattr(context.audit, "take_warning", None)
    state.audit_warning = take() if callable(take) else ""  # CR-18: cleared by the first refresh after the lock
    if previous is not None:
        state.working_context, state.base_context = previous.working_context, previous.base_context
        state.agent_processes = previous.agent_processes
        known = {row.name: row for row in previous.agents}
        for row in state.agents:
            if row.name in known:
                row.state, row.activity = known[row.name].state, known[row.name].activity
    return state
