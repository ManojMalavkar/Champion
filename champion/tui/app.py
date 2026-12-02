"""Champion TUI shell (T9.1): header, six tabs, right panel and footer.

Layout follows docs/tracks/tui.md. The shell shows what the core already has
(model, tokens, access counts, changes, agents from the registry) and says
"not available yet" where the core piece is not built. No mock data.

T9.3: the Conversation tab sends one request at a time. All requests run on
ONE asyncio loop in a background thread that lives as long as the app (the
OpenAI client keeps its HTTP connections on the loop of its first request; a
new loop per request gave "Event loop is closed" on every second request). A
Textual thread worker waits for each request, so the UI stays responsive and
a blocking approver can be added in T9.4. Requests go through
``champion.chat.answer``. UI updates from the worker go
through ``call_from_thread``. Ctrl+C cancels the running request. The logo
state follows the turn: thinking (no tool open), working (a tool runs), idle,
error (the request ended with an error); the pulse comes in T9.2.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, TabbedContent, TabPane

from champion.chat import answer, describe_error, format_event
from champion.core.hooks import ToolEvent
from champion.agents.orchestrator import DECLINED_ANSWER
from champion.tui.conversation import (BUSY_HINT, HINT, ActionBlock, ApprovalScreen, ChatInput, ConversationView,
                                       HintBar, TeeRuntime, command_word)
from champion.tui.logo import LOGO_GIF, LOGO_PNG, LogoState, reduced_motion_from_env
from champion.tui.state import (ORCHESTRATOR, ChampionUIState, apply_event, approval_done, build_state,
                                finish_turn, mark_waiting, start_turn)
from champion.tui.widgets import (AgentSoftware, AgentUsage, ContextSummary, Panel, ResourceUsage, SourceRow,
                                  StatusFooter, TitleBanner)

TITLE = "Champion"  # header title; the "m" was dropped at the user's request (2 Dec 2026)
TABS = (("conversation", "Conversation"), ("settings", "Settings"), ("paths", "Paths & Access"),
        ("files", "Modified Files"), ("history", "Session History"), ("hpc", "HPC Jobs"))
MIN_WIDTH, MIN_HEIGHT = 90, 24  # below this: the minimum-size message instead of the layout
NARROW_WIDTH = 110  # below this the right panel starts hidden (F6 shows it)
REFRESH_SECONDS = 2.0


def tab_note(tab: str, runtime: Any) -> str:
    notes = {
        "settings": "Not available yet: needs the settings keys and session overrides (CR-T9-8, T9.12).",
        "paths": "Choosing None / Read / Edit per path comes in T9.6.\n\nCurrent access: "
                 + runtime.context.level.describe(),
        "files": "The Modified Files table (Time | Agent | Status | File) comes in T9.7.",
        "history": "Not available yet: needs the sessions table (CR-T9-6, T9.10).",
        "hpc": "Not available yet: needs the HPC agent (track T2, T9.9).",
    }
    return notes[tab]


class ChampionApp(App):
    CSS_PATH = "theme.tcss"
    TITLE = TITLE
    BINDINGS = [Binding("f6", "toggle_right", "Right panel", priority=True), Binding("ctrl+q", "quit", "Quit"),
                Binding("ctrl+c", "cancel_turn", "Cancel", priority=True),
                Binding("ctrl+s", "send", "Send", priority=True)]  # Enter is the new line (user's choice)

    def __init__(self, runtime: Any, *, clock: Callable[[], datetime] = datetime.now,
                 logo_path: Path | None = LOGO_PNG, logo_gif: Path | None = LOGO_GIF,
                 reduced_motion: bool | None = None) -> None:
        super().__init__()
        self.runtime = runtime
        self.ui_state: ChampionUIState = build_state(runtime)
        self._clock = clock
        self._logo_path = logo_path
        self._logo_gif = logo_gif
        # T9.2: --reduced-motion, else CHAMPION_TUI_REDUCED_MOTION (Settings tab later, T9.12)
        self.reduced_motion = reduced_motion_from_env() if reduced_motion is None else reduced_motion
        self._right_choice: bool | None = None  # set by F6; None = follow the terminal width
        self.busy = False
        # one loop for all requests (not ``_loop``: Textual's App uses that name for its own loop)
        self._requests_loop: asyncio.AbstractEventLoop | None = None
        self._requests_thread: threading.Thread | None = None
        self._turn_task: asyncio.Task | None = None
        self._actions: ActionBlock | None = None
        self._open_tools = 0
        self._expected_tool_line: str | None = None
        self._last_event: ToolEvent | None = None
        self._declined = False
        # T9.4: the approval waiting on the request thread (event, answer box, dialog)
        self._approval: tuple[threading.Event, list, ApprovalScreen | None] | None = None

    def base_query(self, selector, expect_type=None):
        """query_one on the main screen. ``App.query_one`` searches the active screen only, so while the
        approval dialog is open it would not find the main widgets (refresh timer, tool lines)."""
        screen = self.screen_stack[0] if self.screen_stack else self.screen
        return screen.query_one(selector) if expect_type is None else screen.query_one(selector, expect_type)

    def compose(self) -> ComposeResult:
        with Vertical(id="main"):
            with Horizontal(id="header"):
                yield LogoState(self._logo_path, self._logo_gif, reduced_motion=self.reduced_motion, id="logo")
                with Vertical(id="header-text"):
                    yield TitleBanner(TITLE, id="title")
                    yield SourceRow("working", id="working-row")
                    yield SourceRow("base", id="base-row")
            with Horizontal(id="body"):
                with TabbedContent(id="tabs", initial="conversation"):
                    for tab, label in TABS:
                        with TabPane(label, id=tab):
                            if tab == "conversation":
                                yield ConversationView(id="conversation-log")
                                with Horizontal(id="input-row"):
                                    yield ChatInput(id="chat-input")
                                    send = Button("➤", id="send", tooltip="Send (Ctrl+S)")
                                    send.can_focus = False  # click only; a focusable widget here pulls the tabs back
                                    yield send
                                yield HintBar(HINT, id="input-hint")
                            else:
                                yield Panel(tab_note(tab, self.runtime), id=f"{tab}-note", classes="note")
                with Vertical(id="right"):
                    yield AgentUsage(id="agents")
                    yield AgentSoftware(id="software")
                    yield ResourceUsage(self.disk_target, id="resources")
                    yield ContextSummary(id="context")
            yield StatusFooter(self._clock, id="footer")
        yield Panel(id="too-small")

    def on_mount(self) -> None:
        self.refresh_state()
        self.apply_size(self.size.width, self.size.height)
        self.set_interval(REFRESH_SECONDS, self.refresh_state)
        self.base_query(ChatInput).focus()
        self.runtime.context.approver = self.approve_from_worker  # T9.4: Yes/No dialog

    def on_resize(self, event: events.Resize) -> None:
        self.apply_size(event.size.width, event.size.height)

    # ------------------------------------------------------------ state
    def disk_target(self) -> tuple[Path, str]:
        working = self.ui_state.working_context
        if working is not None and getattr(working, "resolved_path", None):
            return Path(working.resolved_path), "Working path"
        return self.runtime.context.working_directory, "Champion working folder"

    def refresh_state(self) -> None:
        """Read the core again; widgets whose text did not change are not redrawn."""
        self.ui_state = build_state(self.runtime, status=self.ui_state.runtime_status, previous=self.ui_state)
        state = self.ui_state
        self.base_query(LogoState).state = state.runtime_status
        title = TITLE if state.runtime_status == "idle" else f"{TITLE} · {state.runtime_status}"
        self.base_query("#title", Panel).set_text(title)
        self.base_query("#working-row", SourceRow).show(state.working_context)
        self.base_query("#base-row", SourceRow).show(state.base_context)
        self.base_query(AgentUsage).show(state)
        self.base_query(AgentSoftware).show(state)
        self.base_query(ContextSummary).show(state)
        self.base_query(StatusFooter).show(state)
        self.base_query("#paths-note", Panel).set_text(tab_note("paths", self.runtime))

    # ------------------------------------------------------------ layout
    def apply_size(self, width: int, height: int) -> None:
        small = width < MIN_WIDTH or height < MIN_HEIGHT
        self.base_query("#main").display = not small
        message = self.base_query("#too-small", Panel)
        message.display = small
        if small:
            message.set_text(Text(f"Terminal too small: {width}x{height}. "
                                  f"mChampion needs at least {MIN_WIDTH}x{MIN_HEIGHT}."))
        right = self.base_query("#right")
        right.display = self._right_choice if self._right_choice is not None else width >= NARROW_WIDTH

    def action_toggle_right(self) -> None:
        right = self.base_query("#right")
        self._right_choice = not right.display
        right.display = self._right_choice

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        """Back on Conversation the input gets the focus; on other tabs the hidden input lets it go."""
        chat_input = self.base_query(ChatInput)
        if event.pane.id == "conversation":
            if not chat_input.disabled:
                chat_input.focus()
        elif self.focused is chat_input:
            self.set_focus(None)

    # ------------------------------------------------------------ conversation (T9.3)
    def action_send(self) -> None:
        if not self.busy:
            self.base_query(ChatInput).submit()

    def on_text_area_changed(self, event: ChatInput.Changed) -> None:
        if event.text_area.id == "chat-input":
            self.update_send_arrow()

    def update_send_arrow(self) -> None:
        """The arrow is dim while the input is empty and highlighted when there is text to send."""
        ready = bool(self.base_query(ChatInput).text.strip())
        self.base_query("#send", Button).set_class(ready, "-ready")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "send":
            self.action_send()
            if not self.busy:
                self.base_query(ChatInput).focus()

    def set_status(self, status: str) -> None:
        self.ui_state.runtime_status = status
        self.refresh_state()

    def on_chat_input_submitted(self, message: ChatInput.Submitted) -> None:
        if self.busy:
            return
        view = self.base_query(ConversationView)
        text = message.text
        word = command_word(text)
        if word in ("/exit", "/quit"):
            self.exit()
            return
        view.add_user(text)
        if word is not None:
            view.add_note(f"{word}: slash commands come later (T9.5). Use the tabs: Paths & Access, "
                          "Modified Files. Nothing was sent to the model.")
            return
        self.busy = True
        chat_input = self.base_query(ChatInput)
        chat_input.disabled = True
        self.base_query("#send", Button).disabled = True
        self.base_query("#input-hint", HintBar).set_text(BUSY_HINT)
        self._actions = view.start_actions()
        self._open_tools = 0
        start_turn(self.ui_state.agents)  # T9.5: every agent idle, Champion thinking
        self.set_status("thinking")
        self.run_turn(text, time.monotonic())

    def request_loop(self) -> asyncio.AbstractEventLoop:
        """The session's request loop, started on first use and kept until the app closes."""
        if self._requests_loop is None:
            self._requests_loop = asyncio.new_event_loop()
            self._requests_thread = threading.Thread(target=self._requests_loop.run_forever,
                                                     name="champion-requests", daemon=True)
            self._requests_thread.start()
        return self._requests_loop

    def on_unmount(self) -> None:
        self._release_approval(False)  # a request waiting for an answer gets No
        loop, thread = self._requests_loop, self._requests_thread
        if loop is not None and thread is not None:
            loop.call_soon_threadsafe(loop.stop)
            thread.join(timeout=2)
            if not thread.is_alive():
                loop.close()
        self._requests_loop = None

    async def _request(self, text: str) -> bool:
        self._turn_task = asyncio.current_task()
        proxy = TeeRuntime(self.runtime, self._tool_event_from_worker)
        return await answer(proxy, text, self._write_from_worker, self._answer_from_worker)

    @work(thread=True, exclusive=True, group="turn")
    def run_turn(self, text: str, started: float) -> None:
        """Run one request on the session loop and wait for it; the result goes back to the UI thread."""
        outcome = "error"
        try:
            future = asyncio.run_coroutine_threadsafe(self._request(text), self.request_loop())
            outcome = "ok" if future.result() else "error"
        except (asyncio.CancelledError, concurrent.futures.CancelledError):
            outcome = "stopped"
        except Exception as exc:  # not caught by chat.answer: keep the TUI alive
            self.call_from_thread(self.turn_note, f"Error: {describe_error(exc)}")
        finally:
            self._turn_task = None
            self.call_from_thread(self.turn_finished, outcome, time.monotonic() - started)

    def _tool_event_from_worker(self, event: ToolEvent) -> None:
        self._expected_tool_line = format_event(event)
        self.call_from_thread(self.tool_event, event)

    def _write_from_worker(self, line: str) -> None:
        if line == self._expected_tool_line:
            self._expected_tool_line = None
            self.call_from_thread(self.tool_line, line)
        else:
            self.call_from_thread(self.turn_note, line)

    def _answer_from_worker(self, text: str) -> None:
        if text.startswith(DECLINED_ANSWER):
            self._declined = True
        self.call_from_thread(self.base_query(ConversationView).add_answer, text)

    # ------------------------------------------------------------ approval (T9.4)
    def approve_from_worker(self, request: Any) -> bool:
        """``context.approver``: called by a tool on the request thread; waits for the dialog.
        Never blocks the UI thread (there it answers No)."""
        if threading.get_ident() == self._thread_id:
            return False
        done, box = threading.Event(), [False]
        self._approval = (done, box, None)
        try:
            self.call_from_thread(self.show_approval, request)
        except RuntimeError:  # app not running
            return False
        done.wait()
        self._approval = None
        return bool(box[0])

    def show_approval(self, request: Any) -> None:
        if self._approval is None:
            return
        done, box, _ = self._approval
        screen = ApprovalScreen(request)
        self._approval = (done, box, screen)
        if self._actions is not None:
            self._actions.note(f"? approval needed ({request.command_class}): {' '.join(request.argv)[:160]}")
        mark_waiting(self.ui_state.agents, self._approval_agent())
        self.set_status("waiting for approval")
        self.push_screen(screen, callback=self.approval_answered)

    def approval_answered(self, approved: bool | None) -> None:
        if self._actions is not None:
            self._actions.note("approved" if approved else "not approved; nothing was run",
                               "green" if approved else "yellow")
        approval_done(self.ui_state.agents, self._approval_agent())
        if self.busy:
            self.set_status("working")
        self._release_approval(bool(approved))

    def _approval_agent(self) -> str:
        """The agent whose tool asked for approval: the caller of the last tool that started."""
        event = self._last_event
        return (event.agent or ORCHESTRATOR) if event is not None else ORCHESTRATOR

    def _release_approval(self, approved: bool) -> None:
        if self._approval is not None:
            done, box, _ = self._approval
            box[0] = approved
            done.set()

    def tool_event(self, event: ToolEvent) -> None:
        self._open_tools = max(0, self._open_tools + (1 if event.phase == "start" else -1))
        self._last_event = event
        apply_event(self.ui_state.agents, event)  # T9.5: Live Agent Usage
        self.set_status("working" if self._open_tools else "thinking")

    def tool_line(self, line: str) -> None:
        if self._actions is not None and self._last_event is not None:
            self._actions.add(line, self._last_event)

    def turn_note(self, line: str) -> None:
        kind = "error" if line.startswith("Error:") else "stopped" if line.startswith("Stopped:") else "note"
        self.base_query(ConversationView).add_note(line.strip(), kind)

    def turn_finished(self, outcome: str, seconds: float) -> None:
        view = self.base_query(ConversationView)
        if outcome == "ok" and self._declined:
            outcome = "declined"  # the core's fixed answer after a no: the block stays open
        self._declined = False
        if self._actions is not None:
            if self._actions.lines or outcome not in ("ok", "declined"):
                self._actions.finish(outcome, seconds)
            else:
                self._actions.remove()  # no tool call: only the answer is shown
        if outcome == "stopped":
            view.add_note("Stopped by the user. Nothing more is run for this request.", "stopped")
        self._actions = None
        self.busy = False
        chat_input = self.base_query(ChatInput)
        chat_input.disabled = False
        self.base_query("#send", Button).disabled = False
        chat_input.focus()
        self.base_query("#input-hint", HintBar).set_text(HINT)
        finish_turn(self.ui_state.agents, outcome)
        self.set_status("error" if outcome == "error" else "idle")

    def action_cancel_turn(self) -> None:
        loop, task = self._requests_loop, self._turn_task
        if self.busy and loop is not None and task is not None:
            loop.call_soon_threadsafe(task.cancel)  # runs once the request thread is free again
        if self._approval is not None:  # Ctrl+C during the dialog: No, then the request stops
            screen = self._approval[2]
            if screen is not None and screen.is_attached:
                screen.dismiss(False)
            else:
                self._release_approval(False)
