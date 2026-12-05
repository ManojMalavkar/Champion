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


# Title banner: "Champion" in a 2-row half-block font (4 pixel rows), white, bold. The "m" was
# dropped from the header at the user's request (2 Dec 2026): the animated M logo sits beside it.
# Terminals cannot scale fonts, so a compact block-letter title is drawn instead (user request).
# Size (user: 75%, 2 Dec 2026): rows are whole cells, so the 3-row font became 2 rows (67% high,
# 31 instead of 37 columns = 84% wide).
TITLE_FONT = {
    "m": (".....", "####.", "#.#.#", "#.#.#"),
    "C": (".##", "#..", "#..", ".##"),
    "h": ("#..", "###", "#.#", "#.#"),
    "a": ("...", ".##", "#.#", ".##"),
    "p": ("...", "##.", "###", "#.."),
    "i": ("#", ".", "#", "#"),
    "o": ("...", ".#.", "#.#", ".#."),
    "n": ("...", "##.", "#.#", "#.#"),
}
TITLE_ROWS = 2
TITLE_COLOR = "#ffffff"
STATUS_COLORS = {"error": "bold #ff4040", "waiting for approval": "bold #ffb000"}
STATUS_COLOR = "#7fd8f5"


def title_art(word: str) -> list[str]:
    """TITLE_ROWS text rows of ``word`` drawn with half blocks; one blank column between letters."""
    rows = [""] * TITLE_ROWS
    for index, char in enumerate(word):
        glyph = TITLE_FONT[char]
        for row in range(TITLE_ROWS):
            top, bottom = glyph[2 * row], glyph[2 * row + 1]
            rows[row] += "".join("█" if t == "#" and b == "#" else "▀" if t == "#" else "▄" if b == "#" else " "
                                 for t, b in zip(top, bottom))
            if index < len(word) - 1:
                rows[row] += " "
    return rows


class TitleBanner(Panel):
    """The header title: block-letter "Champion" (2 rows) with the state after it on the last
    row, or one bold line when the header is too narrow. ``plain`` stays "Champion · <state>".
    The width is read at every render, so resizing the terminal switches between the two forms."""

    DEFAULT_CSS = "TitleBanner { height: auto; }"
    WORD = "Champion"

    def __init__(self, text: str = WORD, **kwargs) -> None:
        super().__init__(text, **kwargs)
        self._art = title_art(self.WORD)
        self.art_width = len(self._art[0])
        self.status = ""

    def set_text(self, text: Text | str) -> None:
        plain = text.plain if isinstance(text, Text) else str(text)
        if plain == self.plain:
            return
        self.plain = plain
        self.status = plain.split(" · ", 1)[1] if " · " in plain else ""
        self.updates += 1
        self.refresh(layout=True)

    def _status_text(self) -> Text:
        if not self.status:
            return Text()
        return Text(f"  · {self.status}", style=STATUS_COLORS.get(self.status, STATUS_COLOR))

    def uses_art(self, width: int | None = None) -> bool:
        width = self.size.width if width is None else width
        return width >= self.art_width + len(self._status_text().plain) or (width == 0)

    def lines(self, width: int | None = None) -> list[Text]:
        if not self.uses_art(width):
            line = Text()
            line.append(self.WORD, style=f"bold {TITLE_COLOR}")
            line.append_text(self._status_text())
            return [line]
        lines = []
        for row, art in enumerate(self._art):
            line = Text()
            line.append(art, style=f"bold {TITLE_COLOR}")
            if row == TITLE_ROWS - 1:
                line.append_text(self._status_text())
            lines.append(line)
        return lines

    def on_resize(self) -> None:
        self.refresh(layout=True)  # 2 rows <-> 1 row when the width crosses the art width

    def render(self) -> Text:
        return Text("\n").join(self.lines())


def heading(title: str) -> Text:
    return Text(title, style=ACCENT)


class SourceRow(Panel):
    """Working or Base row in the header. Choosing a JobID or location comes in T9.8 (CR-T9-4)."""

    def __init__(self, role: str, context: Any = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.role = role
        self.context = context  # shown once when mounted (welcome card: not updated later)

    def on_mount(self) -> None:
        self.show(self.context)

    def show(self, context: Any) -> None:
        text = Text(no_wrap=True, overflow="ellipsis")  # one row; a narrow welcome card cuts it with …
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
        yield Static("│", classes="sep", id="audit-sep")
        yield Panel(id="audit-busy")

    def on_mount(self) -> None:
        self.tick()
        self.set_interval(1.0, self.tick)
        self.query_one("#audit-sep").display = self.query_one("#audit-busy").display = False

    def show(self, state: ChampionUIState) -> None:
        self.query_one("#llm", Panel).set_text(f"LLM: {state.llm_model}")
        self.query_one("#tokens", Panel).set_text(f"Total Tokens: {state.total_tokens:,}")
        busy = bool(state.audit_warning)  # CR-18: Linux 2 Dec 2026 the TUI crashed on a locked database
        self.query_one("#audit-sep").display = self.query_one("#audit-busy").display = busy
        if busy:
            self.query_one("#audit-busy", Panel).set_text("Audit DB busy (another Champion session?)")

    def tick(self) -> None:
        self.query_one("#clock", Panel).set_text(f"Current Time: {self._clock():%H:%M:%S}")
