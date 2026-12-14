"""Conversation tab (T9.3): your text on the right, answers on the left, no speaker labels.

A turn goes through ``champion.chat.answer``, so error texts, the max-turns
stop, the tokens line and the change summary are the chat's own. The TUI only
places them. Approvals (T9.4): ``ApprovalScreen`` is the Yes/No dialog; the core
keeps the rules (a no ends the request with its fixed answer and the same
request is not asked again in that turn).
"""

from __future__ import annotations

import time
from typing import Any, Callable

from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events
from textual.strip import Strip
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Markdown, Static, TextArea

from champion.core.hooks import ToolEvent
from champion.tui.commands import REGISTRY, SlashCommand, suggestions
from champion.tui.logo import LOGO_PNG, LogoState
from champion.tui.state import ORCHESTRATOR
from champion.tui.widgets import SourceRow, TitleBanner

USER_COLOR = "#12b8f5"
COMMANDS = ("/help", "/level", "/access", "/audit", "/changes", "/undo", "/new", "/usage")
EXIT_COMMANDS = ("/exit", "/quit")
# One shortcut line (user's look request, 1 Dec 2026): (key, label, priority); on a narrow pane the
# highest priority numbers are hidden first, so the line never wraps.
# 3 Dec 2026 (user): Ctrl+C copies and Ctrl+V pastes (the input's own Textual keys); Esc or the Stop
# button (the Send button while a request runs) stops the request.
HINT_ITEMS = (("Ctrl+S", "Send", 0), ("Enter", "Newline", 1), ("Esc", "Stop", 2),
              ("Ctrl+C/V", "Copy/Paste", 3), ("↑↓", "History", 5), ("F6", "Panel", 6), ("Ctrl+Q", "Quit", 4))
HINT_SEP = " │ "
HINT = HINT_SEP.join(f"{key} {label}" for key, label, _ in HINT_ITEMS)
BUSY_HINT = "working... Esc or ■ Stop ends this request"
SEND_LABEL, STOP_LABEL = "Send ➤", "■ Stop"  # one button: Send, and Stop while a request runs
KEY_COLOR, LABEL_COLOR, SEP_COLOR = "#8a93a3", "#5f6b7a", "#3a4656"  # dim grays
PLACEHOLDER_COLOR = "#8a93a3"


def command_word(text: str) -> str | None:
    """The slash command of a one-line input (``/access`` etc.), else None. ``/path/x ...`` is a question."""
    if "\n" in text.strip():
        return None
    word = text.strip().split(maxsplit=1)[0].lower() if text.strip() else ""
    return word if word in COMMANDS + EXIT_COMMANDS else None


class TeeRuntime:
    """The runtime as ``chat.answer`` sees it, but every tool event also goes to ``on_event`` first."""

    def __init__(self, runtime: Any, on_event: Callable[[ToolEvent], None]) -> None:
        self._runtime = runtime
        self._on_event = on_event

    def __getattr__(self, name: str) -> Any:
        return getattr(self._runtime, name)

    async def ask(self, text: str, on_tool_event: Callable[[ToolEvent], None] | None = None):
        def both(event: ToolEvent) -> None:
            self._on_event(event)
            if on_tool_event is not None:
                on_tool_event(event)
        return await self._runtime.ask(text, on_tool_event=both)


class ChatInput(TextArea):
    """Multi-line input: Enter adds a line, Ctrl+S (app binding) or the Send button sends, a paste
    stays one message, Up/Down recall earlier inputs while the box is empty or shows a recalled input.

    User's choice 1 Dec 2026: the user's terminal sends Shift+Enter as plain Enter, so Enter is the
    new line and Ctrl+S sends."""

    NEWLINE_KEYS = ("enter", "shift+enter", "ctrl+j", "alt+enter")
    PLACEHOLDER = "Ask Champion..."  # textual 1.0 TextArea has no placeholder: drawn in render_line

    class Submitted(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    def __init__(self, **kwargs) -> None:
        super().__init__(soft_wrap=True, show_line_numbers=False, tab_behavior="focus", **kwargs)
        self.sent: list[str] = []  # earlier inputs (TextArea.history is the undo history)
        self._index: int | None = None
        # the app's slash-suggestion keys (Up/Down/Tab/Enter/Esc while the box is open); True = used
        self.suggestion_key: Callable[[str], bool] | None = None

    def render_line(self, y: int) -> Strip:
        if self.text or y != 0 or self.disabled:
            return super().render_line(y)
        width = max(1, self.content_region.width)
        hint = Style(color=PLACEHOLDER_COLOR, italic=True)
        text = self.PLACEHOLDER[:width]
        if self.has_focus:  # keep a visible cursor on the first cell
            segments = [Segment(text[0], hint + Style(reverse=True)), Segment(text[1:], hint)]
        else:
            segments = [Segment(text, hint)]
        return Strip(segments).adjust_cell_length(width)

    def _browsing(self) -> bool:
        if not self.text:
            return True
        return self._index is not None and self.text == self.sent[self._index]

    def _recall(self, step: int) -> None:
        if self._index is None:
            index = len(self.sent) - 1 if step < 0 else None
        else:
            index = self._index + step
            if index >= len(self.sent):
                index = None
            index = max(index, 0) if index is not None else None
        self._index = index
        self.text = "" if index is None else self.sent[index]
        self.move_cursor(self.document.end)

    def submit(self) -> bool:
        """Send the text (Ctrl+S, Send button). Returns False when there is nothing to send."""
        if self.disabled or not self.text.strip():
            return False
        text = self.text
        self.sent.append(text)
        self._index = None
        self.clear()
        self.post_message(self.Submitted(text))
        return True

    async def _on_key(self, event: events.Key) -> None:
        if self.suggestion_key is not None and self.suggestion_key(event.key):
            event.prevent_default()
            event.stop()
            return
        if event.key in self.NEWLINE_KEYS:
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return
        if event.key in ("up", "down") and self.sent and self._browsing():
            event.prevent_default()
            event.stop()
            self._recall(-1 if event.key == "up" else 1)
            return
        await super()._on_key(event)


class WelcomeCard(Vertical):
    """The first conversation item (2 Dec 2026; replaces the fixed header): the still M, the title,
    Working and Base as they are when the card is drawn, and the key slash commands. It scrolls away
    with the conversation and is not updated later; a later change is a new conversation event."""

    def __init__(self, working: Any = None, base: Any = None, *, logo_path: Any = LOGO_PNG, **kwargs) -> None:
        super().__init__(classes="welcome", **kwargs)
        self._working, self._base = working, base
        self._logo_path = logo_path
        self.commands_text = command_list([c for c in REGISTRY if c.in_card])

    def compose(self):
        with Horizontal(classes="welcome-top"):
            yield LogoState(self._logo_path, id="logo")  # still M (no animation, user 3 Dec 2026)
            with Vertical(classes="welcome-text"):
                yield TitleBanner(id="title")
                yield SourceRow("working", self._working, id="working-row")
                yield SourceRow("base", self._base, id="base-row")
        yield Static(self.commands_text, classes="welcome-commands")


def command_list(commands: list[SlashCommand], selected: int | None = None) -> Text:
    """One line per command: name in cyan, description in gray; ``selected`` highlighted."""
    width = max((len(c.name) for c in commands), default=0) + 2
    text = Text(no_wrap=True)
    for index, command in enumerate(commands):
        if index:
            text.append("\n")
        if index == selected:
            text.append(f"{command.name:<{width}}{command.description}", style="bold #000000 on #12b8f5")
        else:
            text.append(f"{command.name:<{width}}", style=USER_COLOR)
            text.append(command.description, style="#8a93a3")
    return text


class SlashSuggestions(Static):
    """The command suggestions just above the input while it holds a bare command word ("/", "/j").
    Not focusable: the input keeps the focus and passes Up/Down/Tab/Enter/Esc here."""

    can_focus = False

    class Picked(Message):
        def __init__(self, command: SlashCommand) -> None:
            super().__init__()
            self.command = command

    def __init__(self, **kwargs) -> None:
        super().__init__("", **kwargs)
        self.items: list[SlashCommand] = []
        self.index = 0

    @property
    def visible(self) -> bool:
        return bool(self.display and self.items)

    @property
    def selected(self) -> SlashCommand | None:
        return self.items[self.index] if self.items else None

    def show_for(self, text: str) -> None:
        items = suggestions(text)
        if [c.name for c in items] != [c.name for c in self.items]:
            self.index = 0
        self.items = items
        self.display = bool(items)
        self.refresh(layout=True)

    def hide(self) -> None:
        self.items, self.index = [], 0
        self.display = False

    def move(self, step: int) -> None:
        if self.items:
            self.index = (self.index + step) % len(self.items)
            self.refresh()

    def render(self) -> Text:
        return command_list(self.items, self.index)

    def on_click(self, event: events.Click) -> None:
        offset = event.get_content_offset(self)
        if offset is not None and 0 <= offset.y < len(self.items):
            self.index = offset.y
            self.post_message(self.Picked(self.items[offset.y]))


class ContextEvent(Static):
    """A small conversation event for a context change ("✓ Working model changed" + detail lines)."""

    def __init__(self, title: str, lines: list[str]) -> None:
        text = Text(f"✓ {title}", style="bold green")
        for line in lines:
            text.append(f"\n  {line}", style="grey62")
        super().__init__(text, classes="context-event")
        self.title, self.lines, self.text = title, list(lines), text


class HintBar(Static):
    """The shortcut line under the input: always one row. ``set_text(HINT)`` shows the shortcuts that
    fit (lower-priority ones hidden first), any other text (BUSY_HINT) is shown cut to the width.
    ``plain`` is the text that was set (tests)."""

    DEFAULT_CSS = "HintBar { height: 1; }"

    def __init__(self, text: str = HINT, **kwargs) -> None:
        super().__init__(**kwargs)
        self.plain = text

    def set_text(self, text: str) -> None:
        if text != self.plain:
            self.plain = text
            self.refresh()

    def shown_items(self, width: int | None = None) -> list[tuple[str, str, int]]:
        width = self.content_region.width if width is None else width
        items = list(HINT_ITEMS)
        while len(items) > 1 and len(HINT_SEP.join(f"{k} {l}" for k, l, _ in items)) > width:
            items.remove(max(items, key=lambda item: item[2]))
        return items

    def render(self) -> Text:
        width = max(1, self.content_region.width)
        if self.plain != HINT:
            return Text(self.plain[:width], style=LABEL_COLOR, no_wrap=True)
        line = Text(no_wrap=True)
        for index, (key, label, _) in enumerate(self.shown_items(width)):
            if index:
                line.append(HINT_SEP, style=SEP_COLOR)
            line.append(key, style=KEY_COLOR)
            line.append(f" {label}", style=LABEL_COLOR)
        line.truncate(width)
        return line

    def on_resize(self) -> None:
        self.refresh()


class UserMessage(Static):
    def __init__(self, text: str) -> None:
        super().__init__(Text(text, style=f"bold {USER_COLOR}"), classes="user")
        self.message = text


class AnswerMessage(Markdown):
    def __init__(self, text: str) -> None:
        super().__init__(text, classes="answer")
        self.message = text


class NoteLine(Static):
    def __init__(self, text: str, kind: str = "note") -> None:
        style = {"error": "bold red", "stopped": "yellow", "unavailable": "#ffb000"}.get(kind, "grey62")
        # not the bare class "note": that is the tab-note style (padding 1 2) and gave each
        # tokens line a blank row above and below
        super().__init__(Text(text, style=style), classes=f"turn-note turn-{kind}")
        self.message = text
        self.kind = kind


OUTCOMES = {  # header word, style; only "ok" collapses, the others stay open (T9.4)
    "ok": ("✓ Completed", "green"),
    "error": ("✗ Failed", "bold red"),
    "stopped": ("■ Stopped", "yellow"),
    "declined": ("✗ Not approved", "yellow"),
}


class ActionBlock(Static):
    """Live lines of one request: tool calls (``chat.format_event``, sub-agents indented by the core),
    approval lines, BLOCKED/ERROR in red. Large results show only their size (the core's format).
    On success it collapses to its header, e.g. ``✓ Completed · Linux + PyDyna · 7 tool calls · 4.2 s``;
    a click opens or closes it. On failure, stop or a declined approval it stays open."""

    def __init__(self) -> None:
        super().__init__(classes="action")
        self.lines: list[tuple[str, str]] = []  # (text, style)
        self.agents: list[str] = []
        self.tool_calls = 0
        self.header = "▾ Working..."
        self.header_style = "cyan"
        self.expanded = True
        self.finished = False
        self.shown = Text()  # what is drawn now (for tests and checks)
        self._draw()

    def _draw(self) -> None:
        arrow = "" if not self.finished else ("▾ " if self.expanded else "▸ ")
        text = Text(arrow + self.header, style=self.header_style)
        if self.expanded:
            for line, style in self.lines:
                text.append("\n  " + line, style=style)
        self.shown = text
        self.update(text)

    def add(self, line: str, event: ToolEvent) -> None:
        style = "red" if ("BLOCKED:" in line or "ERROR:" in line or "Not run:" in line) else "grey62"
        self.lines.append((line, style))
        if event.phase == "start":
            self.tool_calls += 1
        if event.agent != ORCHESTRATOR and event.agent not in self.agents:
            self.agents.append(event.agent)
        self._draw()

    def note(self, line: str, style: str = "yellow") -> None:
        """An approval line (asked / approved / not approved)."""
        self.lines.append((line, style))
        self._draw()

    @property
    def plain_lines(self) -> list[str]:
        return [line for line, _ in self.lines]

    def finish(self, outcome: str, seconds: float) -> None:
        word, style = OUTCOMES[outcome]
        parts = [word]
        if self.agents:
            parts.append(" + ".join(self.agents))
        parts += [f"{self.tool_calls} tool call{'s' if self.tool_calls != 1 else ''}", f"{seconds:.1f} s"]
        self.header = " · ".join(parts)
        self.header_style = style
        self.finished = True
        self.expanded = outcome != "ok"
        self._draw()

    def on_click(self) -> None:
        if self.finished:
            self.expanded = not self.expanded
            self._draw()


ARM_SECONDS = 0.5  # keys or clicks in the first moment after the dialog opens do not answer it


class ApprovalScreen(ModalScreen[bool]):
    """Yes/No for one ``ApprovalRequest`` (its own ``describe()`` text). Focus starts on No; Esc or N
    is No, Y is Yes. Input typed before the dialog (or in its first ``ARM_SECONDS``) never answers it."""

    BINDINGS = [Binding("escape", "answer(False)", "No"), Binding("n", "answer(False)", "No"),
                Binding("y", "answer(True)", "Yes")]

    def __init__(self, request: Any, *, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(id="approval")
        self.request = request
        self._clock = clock
        self._armed_at = float("inf")
        self.ignored = 0  # early keys/clicks that were not taken as an answer

    def compose(self):
        with Vertical(id="approval-box"):
            yield Static(Text(self.request.describe()), id="approval-text")
            yield Static(Text("Approve? Y yes · N or Esc no", style="bold"), id="approval-hint")
            with Horizontal(id="approval-buttons"):
                yield Button("Yes", id="yes", variant="warning")
                yield Button("No", id="no", variant="primary")

    def on_mount(self) -> None:
        self.query_one("#no", Button).focus()
        self._armed_at = self._clock() + ARM_SECONDS

    @property
    def armed(self) -> bool:
        return self._clock() >= self._armed_at

    def action_answer(self, approved: bool) -> None:
        if not self.armed:
            self.ignored += 1
            return
        self.dismiss(approved)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_answer(event.button.id == "yes")


class ConversationView(VerticalScroll):
    """The message list. All methods run on the UI thread. Not focusable: the focus stays in the
    input (a focused list here would pull the tabs back to Conversation); scroll with the mouse."""

    can_focus = False

    def _add(self, widget) -> Any:
        self.mount(widget)
        self.scroll_end(animate=False)
        return widget

    def add_user(self, text: str) -> UserMessage:
        return self._add(UserMessage(text))

    def add_answer(self, text: str) -> AnswerMessage:
        return self._add(AnswerMessage(text))

    def add_note(self, text: str, kind: str = "note") -> NoteLine:
        return self._add(NoteLine(text, kind))

    def start_actions(self) -> ActionBlock:
        return self._add(ActionBlock())

    def add_context_event(self, title: str, lines: list[str]) -> ContextEvent:
        return self._add(ContextEvent(title, lines))

    def messages(self) -> list[Any]:
        kinds = (UserMessage, AnswerMessage, NoteLine, ActionBlock, ContextEvent)
        return [w for w in self.children if isinstance(w, kinds)]
