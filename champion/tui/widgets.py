"""Header rows, right panel and footer of the TUI shell (T9.1).

Each widget only shows a ``ChampionUIState`` (``state.py``); none checks
access, changes files or calls agents. ``Panel.set_text`` redraws only when the
text really changed, so the 1 s clock does not redraw the other widgets.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Static

from champion.tui import resources
from champion.tui.state import ChampionUIState

ACCENT = "bold #12b8f5"
ACCESS_COLORS = {"none": "grey50", "read": "green", "edit": "dark_orange"}
STATE_MARKS = {"idle": ("○", "grey50"), "thinking": ("●", "cyan"), "running": ("●", "green"),
               "waiting": ("●", "yellow"), "completed": ("●", "grey70"), "error": ("●", "red")}
LEVEL_COLORS = {"ok": "green", "warning": "yellow", "critical": "red", "unknown": "grey50"}


class Panel(Static):
    """Static that remembers its text and skips redraws when nothing changed."""

    def __init__(self, text: Text | str = "", **kwargs) -> None:
        super().__init__(text, **kwargs)
        self.updates = 0
        self.plain = text.plain if isinstance(text, Text) else str(text)
        self.text = text if isinstance(text, Text) else Text(str(text))  # last text with its colours
        self._key: Any = (self.plain, ()) if isinstance(text, str) else None

    def set_text(self, text: Text | str) -> None:
        text = Text(text) if isinstance(text, str) else text
        key = (text.plain, tuple((s.start, s.end, str(s.style)) for s in text.spans))
        if key == self._key:
            return
        self._key, self.plain, self.text = key, text.plain, text
        self.updates += 1
        self.update(text)


# Title: one row of bold white "Champion" (user's choice, 2 Dec 2026: the block letters were too
# big; braille letters in one row were unreadable). The "m" is not written: the M logo is beside it.
TITLE_COLOR = "#ffffff"
STATUS_COLORS = {"error": "bold #ff4040", "waiting for approval": "bold #ffb000"}
STATUS_COLOR = "#7fd8f5"


class TitleBanner(Panel):
    """The header title: one row, bold white "Champion", the state after it in its colour.
    ``plain`` stays "Champion · <state>"."""

    DEFAULT_CSS = "TitleBanner { height: 1; }"
    WORD = "Champion"

    def __init__(self, text: str = WORD, **kwargs) -> None:
        super().__init__(text, **kwargs)
        self.status = ""

    def set_text(self, text: Text | str) -> None:
        plain = text.plain if isinstance(text, Text) else str(text)
        if plain == self.plain:
            return
        self.plain = plain
        self.status = plain.split(" · ", 1)[1] if " · " in plain else ""
        self.updates += 1
        self.refresh()

    def _status_text(self) -> Text:
        if not self.status:
            return Text()
        return Text(f"  · {self.status}", style=STATUS_COLORS.get(self.status, STATUS_COLOR))

    def render(self) -> Text:
        line = Text(no_wrap=True)
        line.append(self.WORD, style=f"bold {TITLE_COLOR}")
        line.append_text(self._status_text())
        return line


def heading(title: str) -> Text:
    return Text(title, style=ACCENT)


class SourceRow(Panel):
    """Working or Base row in the header. Choosing a JobID or location comes in T9.8 (CR-T9-4)."""

    def __init__(self, role: str, **kwargs) -> None:
        super().__init__(**kwargs)
        self.role = role

    def on_mount(self) -> None:
        self.show(None)

    def show(self, context: Any) -> None:
        text = Text()
        text.append(f"{self.role.capitalize():<8}", style="bold #ffffff")
        text.append("│ ", style="#3a4656")
        if context is None:
            text.append("Not selected", style="#8a93a3")
            text.append("  (JobID or Location)", style="#5f6b7a")  # choosing one comes in T9.8
        else:
            source = getattr(context, "source_type", "")
            job = getattr(context, "job_id", None)
            text.append(f"{'JobID ' + str(job) if job else source:<14}│ {getattr(context, 'resolved_path', '')}  ")
            access = getattr(context, "access", "none")
            text.append(f"[{access}]", style=ACCESS_COLORS.get(access, "grey50"))
        self.set_text(text)


class AgentUsage(Panel):
    def show(self, state: ChampionUIState) -> None:
        text = heading("LIVE AGENT USAGE")
        for row in state.agents:
            mark, color = STATE_MARKS.get(row.state, STATE_MARKS["idle"])
            indent = "  " * max(row.depth - 1, 0)
            text.append(f"\n{indent}{mark} ", style=color)
            text.append(row.name)
            text.append(f"\n{indent}  {row.activity or row.state}", style="grey50")
        self.set_text(text)


class AgentSoftware(Panel):
    """Software started by agents only (process registry, CR-T9-7); nothing else is shown."""

    def show(self, state: ChampionUIState) -> None:
        text = heading("AGENT SOFTWARE")
        if not state.agent_processes:
            text.append("\nnone started by agents", style="grey50")
        for process in state.agent_processes:
            text.append("\n● ", style="green")
            text.append(f"{getattr(process, 'label', process)}  PID {getattr(process, 'pid', '?')}")
        self.set_text(text)


class ResourceUsage(Panel):
    def __init__(self, disk_target: Callable[[], tuple[Path, str]], *, meminfo: Path = resources.MEMINFO,
                 thresholds: dict | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._disk_target = disk_target
        self._meminfo = meminfo
        self._thresholds = thresholds or resources.DEFAULT_THRESHOLDS

    def on_mount(self) -> None:
        self.refresh_usage()
        self.set_interval(5.0, self.refresh_usage)

    def refresh_usage(self) -> None:
        ram = resources.memory_usage(self._meminfo)
        path, label = self._disk_target()
        disk = resources.disk_usage(path)
        text = Text()
        color = LEVEL_COLORS[resources.ram_level(ram, self._thresholds)]
        # short lines: the right panel is 30 columns wide and must not wrap
        if ram:
            used, total = resources.human(ram.used), resources.human(ram.total)
            if used.split()[-1] == total.split()[-1]:  # same unit: "55.2 / 125.4 GB"
                used = used.split()[0]
            text.append(f"RAM   {ram.percent:.0f}%  {used} / {total}", style=color)
        else:
            text.append("RAM   n/a", style=color)
        color = LEVEL_COLORS[resources.disk_level(disk, self._thresholds)]
        text.append(f"\nDisk  {100 - disk.percent:.0f}% free  {resources.human(disk.free)}"
                    if disk else "\nDisk  n/a", style=color)
        text.append(f"\n{label}", style="grey50")
        self.set_text(text)


class ContextSummary(Panel):
    def show(self, state: ChampionUIState) -> None:
        text = heading("CONTEXT")
        for label, value in (("Files affected", state.files_affected), ("Read paths", state.read_path_count),
                             ("Edit paths", state.edit_path_count)):
            text.append(f"\n{label:<16}{value:>4}")
        self.set_text(text)


class StatusFooter(Horizontal):
    """LLM | Total Tokens | Current Time; the clock part alone is redrawn every second."""

    def __init__(self, clock: Callable[[], datetime] = datetime.now, **kwargs) -> None:
        super().__init__(**kwargs)
        self._clock = clock

    def compose(self) -> ComposeResult:
        yield Panel(id="llm")
        yield Static("│", classes="sep")
        yield Panel(id="tokens")
        yield Static("│", classes="sep")
        yield Panel(id="clock")

    def on_mount(self) -> None:
        self.tick()
        self.set_interval(1.0, self.tick)

    def show(self, state: ChampionUIState) -> None:
        self.query_one("#llm", Panel).set_text(f"LLM: {state.llm_model}")
        self.query_one("#tokens", Panel).set_text(f"Total Tokens: {state.total_tokens:,}")

    def tick(self) -> None:
        self.query_one("#clock", Panel).set_text(f"Current Time: {self._clock():%H:%M:%S}")
