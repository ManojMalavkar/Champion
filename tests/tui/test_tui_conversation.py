"""T9.3: Conversation tab (Textual pilot, headless, fake model, no network)."""

import asyncio
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("textual")

from fake_model import FakeModel, text, tool_call  # noqa: E402

from champion.agents.orchestrator import NO_TOOL_NOTE  # noqa: E402
from champion.core.config import load_config  # noqa: E402
from champion.core.runtime import ChampionRuntime  # noqa: E402
from champion.tui.app import ChampionApp  # noqa: E402
from champion.agents.orchestrator import DECLINED_ANSWER  # noqa: E402
from champion.chat import format_event  # noqa: E402
from champion.core.hooks import ToolEvent  # noqa: E402
from textual.widgets import TabbedContent, Tabs  # noqa: E402

from champion.tui import commands  # noqa: E402
from champion.tui.conversation import (ARM_SECONDS, HINT, ActionBlock, AnswerMessage, ApprovalScreen,  # noqa: E402
                                       ChatInput, ContextEvent, ConversationView, HintBar, NoteLine,
                                       SlashSuggestions, UserMessage, WelcomeCard, command_word)
from champion.tui.logo import (LOGO_CELLS, LOGO_GIF, LOGO_PNG, LogoState, gif_frames,  # noqa: E402
                               image_lines, reduced_motion_from_env)
from champion.tui.widgets import Panel  # noqa: E402

FIXED = datetime(2026, 11, 22, 10, 0, 0)


def no_tool(answer: str) -> str:
    """An answer that used no tool, as the core shows it since CR-14 (the TUI shows it unchanged)."""
    return f"{answer}\n\n{NO_TOOL_NOTE}"


class SlowModel(FakeModel):
    """Waits until cancelled (for Ctrl+C)."""

    def __init__(self) -> None:
        super().__init__([])
        self.entered = False

    async def get_response(self, *args, **kwargs):
        self.entered = True
        await asyncio.sleep(60)
        raise AssertionError("not cancelled")


class LoopBoundModel(FakeModel):
    """Like the OpenAI client: keeps a resource on the loop of its first request (its HTTP pool).
    A later request on another loop fails as on Linux: RuntimeError('Event loop is closed')."""

    def __init__(self, outputs) -> None:
        super().__init__(outputs)
        self.loop = None

    async def get_response(self, *args, **kwargs):
        loop = asyncio.get_running_loop()
        if self.loop is None:
            self.loop = loop
        elif self.loop is not loop:
            raise RuntimeError("Event loop is closed")
        return await super().get_response(*args, **kwargs)


def make_app(tmp_path: Path, model, level: str | None = None) -> ChampionApp:
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    (folder / "config.yaml").write_text("llm:\n  model_id: test-model\n")
    extra = {"level": level} if level else {}  # 1.2 = working folder read and edit (the user's level)
    runtime = ChampionRuntime(load_config(folder / "config.yaml", env={}, cwd=tmp_path), model=model, **extra)
    return ChampionApp(runtime, clock=lambda: FIXED, logo_path=None)


def run_app(app, check, size=(140, 40)):
    async def go():
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            # wait until the main screen is built: one pause was sometimes too short on a busy machine
            # (flaky NoMatches for LogoState in 1 of ~20 runs, 2 Dec 2026)
            for _ in range(100):
                if app.screen.query(LogoState) and app.screen.query(ChatInput):
                    break
                await asyncio.sleep(0.05)
            await pilot.pause()
            await check(app, pilot)
    asyncio.run(go())


async def send(app, pilot, message: str) -> None:
    app.query_one(ChatInput).text = message
    await pilot.press("ctrl+s")  # Ctrl+S sends; Enter is the new line (user's choice, 1 Dec 2026)
    await pilot.pause()


async def wait_turn(app, pilot, timeout: float = 10.0) -> None:
    for _ in range(int(timeout / 0.05)):
        if not app.busy:
            break
        await asyncio.sleep(0.05)
    await pilot.pause()
    assert not app.busy, "turn did not finish"


def items(app, kind):
    return [w for w in app.query_one(ConversationView).messages() if isinstance(w, kind)]


def test_tui_question_right_answer_left_no_labels(tmp_path):
    model = FakeModel([text("**Found** 4 duplicate PART IDs.")])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        assert app.focused is app.query_one(ChatInput)
        await send(app, pilot, "Find duplicate PART IDs")
        await wait_turn(app, pilot)
        [user] = items(app, UserMessage)
        [reply] = items(app, AnswerMessage)
        assert user.message == "Find duplicate PART IDs" and user.styles.text_align == "right"
        assert reply.message == no_tool("**Found** 4 duplicate PART IDs.")
        assert reply.region.x < user.region.x + user.region.width - len(user.message)  # answer starts further left
        notes = [n.message for n in items(app, NoteLine)]
        assert notes == ["[120 tokens, 1 model call(s)]"]  # the chat's own tokens line
        shown = " ".join([user.message, reply.message, *notes])
        assert "you>" not in shown and "champion>" not in shown  # no speaker labels
        assert items(app, ActionBlock) == []  # no tool call, no action block
        assert app.query_one("#tokens", Panel).plain == "Total Tokens: 120"
        assert app.query_one(LogoState).state == "idle"
        assert app.query_one(ChatInput).text == "" and not app.query_one(ChatInput).disabled

    run_app(app, check)


def test_tui_requests_share_one_loop_no_event_loop_closed(tmp_path):
    model = LoopBoundModel([text("one"), tool_call("session_info"), text("two"), text("three")])
    app = make_app(tmp_path, model)
    threads = []

    async def check(app, pilot):
        for question in ("first", "which level", "third"):
            await send(app, pilot, question)
            await wait_turn(app, pilot)
        assert [a.message for a in items(app, AnswerMessage)] == [no_tool("one"), "two", no_tool("three")]
        assert not [n for n in items(app, NoteLine) if n.kind == "error"]
        assert app.query_one(LogoState).state == "idle"
        threads.append(app._requests_thread)
        for line in app.query_one("#resources", Panel).plain.splitlines():
            assert len(line) <= 28, line  # right panel lines do not wrap

    run_app(app, check)
    assert threads[0] is not None and not threads[0].is_alive()  # loop stopped when the app closed


def test_tui_tool_calls_shown_in_action_block(tmp_path):
    model = FakeModel([tool_call("session_info"), text("Level 1.1.")])
    app = make_app(tmp_path, model)
    statuses = []
    original = app.set_status

    def spy(status):
        statuses.append(status)
        original(status)

    app.set_status = spy

    async def check(app, pilot):
        await send(app, pilot, "Which access level?")
        await wait_turn(app, pilot)
        [block] = items(app, ActionBlock)
        first, second = (line.strip() for line in block.plain_lines)  # chat.format_event lines
        assert first.startswith("-> session_info(") and second.startswith("<- session_info:")
        assert block.header.startswith("✓ Completed") and "1 tool call" in block.header
        assert [a.message for a in items(app, AnswerMessage)] == ["Level 1.1."]
        assert statuses[0] == "thinking" and "working" in statuses and statuses[-1] == "idle"
        # T9.4: success collapses to the header; a click opens it, another closes it
        assert not block.expanded and "session_info" not in block.shown.plain
        assert block.shown.plain.startswith("▸ ✓ Completed")
        await pilot.click(ActionBlock)
        assert block.expanded and "-> session_info(" in block.shown.plain
        await pilot.click(ActionBlock)
        assert not block.expanded

    run_app(app, check)


def test_tui_error_keeps_app_usable_and_logo_red(tmp_path):
    model = FakeModel([])  # no scripted output: the model raises
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        await send(app, pilot, "hello")
        await wait_turn(app, pilot)
        errors = [n for n in items(app, NoteLine) if n.kind == "error"]
        assert errors and errors[0].message.startswith("Error: AssertionError")
        assert app.query_one(LogoState).state == "error"
        assert app.ui_state.runtime_status == "error"
        model.outputs.append(text("ok now"))
        await send(app, pilot, "again")
        await wait_turn(app, pilot)
        assert [a.message for a in items(app, AnswerMessage)] == [no_tool("ok now")]
        assert app.query_one(LogoState).state == "idle"

    run_app(app, check)


def test_tui_ctrl_c_cancels_running_request(tmp_path):
    model = SlowModel()
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        await send(app, pilot, "long job")
        for _ in range(100):
            if model.entered:
                break
            await asyncio.sleep(0.05)
        assert app.busy and app.query_one(ChatInput).disabled
        assert "Ctrl+C" in app.query_one("#input-hint", HintBar).plain
        await pilot.press("ctrl+c")
        await wait_turn(app, pilot, timeout=5)
        assert any(n.kind == "stopped" and "Stopped by the user" in n.message for n in items(app, NoteLine))
        assert app.query_one(LogoState).state == "idle"
        assert not app.query_one(ChatInput).disabled
        assert app.is_running  # Ctrl+C did not quit the app

    run_app(app, check)


def test_tui_enter_sends_newline_keys_add_lines(tmp_path):
    model = FakeModel([text("two lines received")])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        await pilot.press("a", "enter", "b", "ctrl+j", "c", "shift+enter", "d")
        assert app.query_one(ChatInput).text == "a\nb\nc\nd"  # Enter (and Ctrl+J, Shift+Enter) add a line
        assert items(app, UserMessage) == [] and model.calls == []  # nothing sent yet
        await pilot.press("ctrl+s")
        await wait_turn(app, pilot)
        assert [u.message for u in items(app, UserMessage)] == ["a\nb\nc\nd"]  # one message
        await pilot.press("ctrl+s")  # empty box: nothing is sent
        await pilot.pause()
        assert len(items(app, UserMessage)) == 1

    run_app(app, check)


def test_tui_send_button_sends_and_is_disabled_while_running(tmp_path):
    model = SlowModel()
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        app.query_one(ChatInput).text = "via button"
        await pilot.click("#send")
        for _ in range(100):
            if model.entered:
                break
            await asyncio.sleep(0.05)
        assert [u.message for u in items(app, UserMessage)] == ["via button"]
        assert app.busy and app.query_one("#send").disabled
        await pilot.press("ctrl+c")
        await wait_turn(app, pilot, timeout=5)
        assert not app.query_one("#send").disabled and app.focused is app.query_one(ChatInput)

    run_app(app, check)


def test_tui_up_down_recall_history(tmp_path):
    model = FakeModel([text("one"), text("two")])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        chat_input = app.query_one(ChatInput)
        await send(app, pilot, "first")
        await wait_turn(app, pilot)
        await send(app, pilot, "second")
        await wait_turn(app, pilot)
        await pilot.press("up")
        assert chat_input.text == "second"
        await pilot.press("up")
        assert chat_input.text == "first"
        await pilot.press("down")
        assert chat_input.text == "second"
        await pilot.press("down")
        assert chat_input.text == ""

    run_app(app, check)


def test_tui_slash_commands_not_sent_to_model(tmp_path):
    model = FakeModel([])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        await send(app, pilot, "/access")
        assert model.calls == [] and not app.busy
        assert any("not a TUI command yet" in n.message for n in items(app, NoteLine))

    run_app(app, check)
    assert command_word("/access") == "/access"
    assert command_word("/CAE/M250/model what is in it?") is None  # a path is a question
    assert command_word("/access\nmore") is None


# ------------------------------------------------------------ welcome card + slash commands (2 Dec 2026)
def names(found) -> list[str]:
    return [command.name for command in found]


def test_tui_slash_registry_filters_and_parses():
    assert names(commands.suggestions("/")) == ["/model", "/base_model", "/jobid", "/paths", "/jobs", "/changes"]
    assert names(commands.suggestions("/m")) == ["/model"]
    assert names(commands.suggestions("/b")) == ["/base_model"]
    assert names(commands.suggestions("/j")) == ["/jobid", "/jobs"]
    assert names(commands.suggestions("/J")) == ["/jobid", "/jobs"]
    assert commands.suggestions("/model x") == [] and commands.suggestions("hi /") == []
    assert commands.suggestions("/x") == [] and commands.suggestions("") == []
    command, argument = commands.parse("/model /CAE/M250/FFB/current")
    assert command.name == "/model" and argument == "/CAE/M250/FFB/current"
    assert commands.parse("/jobid 458721")[1] == "458721" and commands.parse("/jobid")[1] == ""
    assert commands.parse("/CAE/M250 what is in it?") is None  # a path is a question
    assert commands.parse("/model\nmore") is None
    assert [c.name for c in commands.REGISTRY if c.in_card] == ["/model", "/base_model", "/jobid"]


def test_tui_welcome_card_first_item_snapshot_scrolls_away(tmp_path):
    app = make_app(tmp_path, FakeModel([]))

    async def check(app, pilot):
        view = app.query_one(ConversationView)
        card = view.children[0]
        assert isinstance(card, WelcomeCard) and card.query_one(LogoState) is app.query_one(LogoState)
        rows = card.commands_text.plain.splitlines()
        assert [row.split()[0] for row in rows] == ["/model", "/base_model", "/jobid"]
        assert "Not selected" in app.query_one("#working-row", Panel).plain
        assert card.styles.border_top[0] == "solid"  # square corners
        # a later state change does not rewrite the old card (a change is a new conversation event)
        app.ui_state.working_context = object()
        app.refresh_state()
        await pilot.pause()
        assert "Not selected" in app.query_one("#working-row", Panel).plain
        for number in range(40):
            view.add_note(f"note {number}")
        await pilot.pause()
        await pilot.pause()
        assert view.scroll_offset.y >= card.outer_size.height  # not pinned: scrolled out of view
        event = view.add_context_event("Working model changed", ["JobID 458721", "Location /CAE/M250/run_042"])
        assert isinstance(event, ContextEvent) and event in view.messages()
        assert event.text.plain.startswith("✓ Working model changed\n  JobID 458721")

    run_app(app, check)


def test_tui_slash_suggestions_filter_keys_and_run(tmp_path):
    model = FakeModel([])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        box, chat = app.query_one(SlashSuggestions), app.query_one(ChatInput)
        assert not box.display
        await pilot.press("/")
        assert box.display and len(box.items) == 6
        row, panel = box.region, app.query_one("#input-row").region
        assert row.y + row.height == panel.y  # just above the input
        await pilot.press("j")
        assert names(box.items) == ["/jobid", "/jobs"] and box.selected.name == "/jobid"
        await pilot.press("down")
        assert box.selected.name == "/jobs"
        await pilot.press("up")
        assert box.selected.name == "/jobid" and chat.text == "/j"  # Up/Down do not recall history here
        await pilot.press("tab")
        assert chat.text == "/jobid" and names(box.items) == ["/jobid"] and chat.has_focus
        await pilot.press("escape")
        assert not box.display and chat.text == "/jobid"
        await pilot.press("backspace")
        assert box.display and names(box.items) == ["/jobid"]  # typing again shows them ("/jobi")
        await pilot.press("space")
        assert not box.display  # "/jobi " is no longer a bare command word
        chat.text = ""
        await pilot.press("/", "m", "enter")  # Enter runs the selected command
        await pilot.pause()
        assert not box.display and chat.text == "" and model.calls == [] and not app.busy
        assert items(app, UserMessage)[-1].message == "/model"
        note = items(app, NoteLine)[-1]
        assert note.message.startswith("Set Working: not available yet") and "CR-T9-4" in note.message
        assert "Nothing was changed" in note.message and "turn-unavailable" in note.classes
        await pilot.press("/", "backspace")
        assert not box.display

    run_app(app, check)


def test_tui_slash_click_argument_tabs_and_small_layout(tmp_path):
    model = FakeModel([])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        tabs = app.query_one(TabbedContent)
        await pilot.press("/")
        await pilot.click("#suggestions", offset=(3, 1 + 3))  # 4th row (/paths), below the top border
        await pilot.pause()
        assert tabs.active == "paths" and items(app, UserMessage)[-1].message == "/paths"
        tabs.active = "conversation"
        await pilot.pause()
        await send(app, pilot, "/jobid 458721")  # with an argument: sent with Ctrl+S
        note = items(app, NoteLine)[-1].message
        assert "track T2" in note and '"458721" was not used' in note and model.calls == []
        await send(app, pilot, "/changes")
        assert tabs.active == "files"
        await pilot.resize_terminal(80, 22)  # small layout: conversation only
        await pilot.pause()
        await pilot.pause()
        assert tabs.active == "conversation" and not tabs.query_one(Tabs).display
        assert not app.query_one("#right").display and app.query_one("#footer").display
        await send(app, pilot, "/jobs")
        assert tabs.active == "conversation"
        assert "not shown in the small layout" in items(app, NoteLine)[-1].message

    run_app(app, check)


# ------------------------------------------------------------ title, send arrow, spacing (1 Dec 2026)
def test_tui_title_block_letters_champion_white_no_m():
    from champion.tui.widgets import TITLE_COLOR, TitleBanner, title_art
    title = TitleBanner()
    assert title.WORD == "Champion" and title_art("Champion") == [row[6:] for row in title_art("mChampion")]
    rows = title.lines(width=80)
    # no m and about 75% of the 3-row size (the user's requests, 2 Dec 2026): 2 rows, 31 columns
    assert len(rows) == 2 and title.art_width == 31
    for row in rows:
        [span] = row.spans
        assert TITLE_COLOR in str(span.style) and "bold" in str(span.style)
    title.set_text("Champion · thinking")
    rows = title.lines(width=80)
    assert rows[1].plain.endswith("  · thinking") and title.plain == "Champion · thinking"
    [line] = title.lines(width=30)  # too narrow for the art: one bold line
    assert line.plain == "Champion  · thinking"
    assert TITLE_COLOR in str(line.spans[0].style)


def test_tui_layout_title_arrow_and_resize(tmp_path):
    app = make_app(tmp_path, FakeModel([]))

    async def check(app, pilot):
        for size in ((140, 40), (110, 30), (90, 24), (140, 40)):  # resizing back and forth
            await pilot.resize_terminal(*size)
            await pilot.pause()
            await pilot.pause()
            assert not app.query("#header") and app.query_one("#tabs").region.y == 0, size  # tabs on top
            title = app.query_one("#title")
            assert title.region.height == 2 and title.uses_art(), size  # the 2-row title, on the card
            base, logo = app.query_one("#base-row").region, app.query_one("#logo").region
            assert base.y + base.height <= logo.y + 5, size  # title + Working + Base fit the 5 logo rows
            row, arrow, box = (app.query_one("#input-row").region, app.query_one("#send").region,
                               app.query_one(ChatInput).region)
            assert str(app.query_one("#send").label) == "➤" and arrow.width == 3 and arrow.height == 1, size
            assert arrow.x + arrow.width == row.x + row.width - 1, size  # right edge, inside the border
            assert arrow.y == row.y + 1 and box.x + box.width == arrow.x, size
            assert len(app.query("TabPane")) == 6 and app.query_one("#footer").region.height == 1

    run_app(app, check)


def test_tui_shortcuts_one_line_hide_low_priority_first():
    assert HINT == "Ctrl+S Send │ Enter Newline │ ↑↓ History │ Ctrl+C Cancel │ F6 Panel │ Ctrl+Q Quit"
    bar = HintBar()
    assert [k for k, _, _ in bar.shown_items(200)] == ["Ctrl+S", "Enter", "↑↓", "Ctrl+C", "F6", "Ctrl+Q"]
    assert [k for k, _, _ in bar.shown_items(len(HINT) - 1)] == ["Ctrl+S", "Enter", "↑↓", "Ctrl+C", "Ctrl+Q"]
    assert len(HINT) == 81
    assert [k for k, _, _ in bar.shown_items(60)] == ["Ctrl+S", "Enter", "Ctrl+C", "Ctrl+Q"]  # 57 chars
    assert [k for k, _, _ in bar.shown_items(55)] == ["Ctrl+S", "Enter", "Ctrl+C"]
    assert [k for k, _, _ in bar.shown_items(12)] == ["Ctrl+S"]  # never less than Send


def test_tui_shortcut_line_and_card_at_sizes(tmp_path):
    app = make_app(tmp_path, FakeModel([]))

    async def check(app, pilot):
        for size, right in (((140, 40), True), ((110, 30), True), ((90, 24), False), ((90, 24), True),
                            ((140, 40), True)):
            await pilot.resize_terminal(*size)
            await pilot.pause()
            if app.query_one("#right").display != right:
                await pilot.press("f6")
            await pilot.pause()
            await pilot.pause()
            bar = app.query_one(HintBar)
            line = bar.render()
            assert bar.region.height == 1 and line.cell_len <= bar.content_region.width, (size, right)
            assert line.plain.startswith("Ctrl+S Send"), (size, line.plain)
            # welcome card: title rows, then Working, then Base, inside the 5 logo rows, nothing overlapping
            card, logo = app.query_one("#welcome").region, app.query_one("#logo").region
            title, working, base = (app.query_one("#title").region, app.query_one("#working-row").region,
                                    app.query_one("#base-row").region)
            assert logo.y == card.y + 1 and logo.x >= card.x + 1, size  # inside the square border
            assert title.y == logo.y and working.y == title.y + title.height and base.y == working.y + 1, size
            assert base.y + base.height <= logo.y + 5 and title.x == working.x == base.x, size
            assert title.x >= logo.x + logo.width, size  # branding beside the logo, not over it

    run_app(app, check)


def test_tui_send_arrow_dim_when_empty_highlighted_with_text(tmp_path):
    app = make_app(tmp_path, FakeModel([text("ok")]))

    async def check(app, pilot):
        arrow = app.query_one("#send")
        assert not arrow.has_class("-ready")
        await pilot.press("h", "i")
        assert arrow.has_class("-ready")
        await pilot.press("backspace", "backspace")
        assert not arrow.has_class("-ready")
        await pilot.press(" ", "enter")  # only blanks: still dim
        assert not arrow.has_class("-ready")
        await pilot.press("x", "ctrl+s")  # sent: the box is cleared and the arrow dims again
        await wait_turn(app, pilot)
        assert app.query_one(ChatInput).text == "" and not arrow.has_class("-ready")

    run_app(app, check)


def test_tui_placeholder_shown_only_when_empty(tmp_path):
    app = make_app(tmp_path, FakeModel([]))

    async def check(app, pilot):
        chat = app.query_one(ChatInput)
        assert chat.render_line(0).text.startswith("Ask Champion...")
        await pilot.press("h", "i")
        assert chat.text == "hi" and "Ask Champion" not in chat.render_line(0).text

    run_app(app, check)


def test_tui_compact_spacing_no_blank_rows_inside_a_turn(tmp_path):
    model = FakeModel([tool_call("session_info"), text("Level 1.1."), text("Second.")])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        await send(app, pilot, "Which access level?")
        await wait_turn(app, pilot)
        await send(app, pilot, "Again?")
        await wait_turn(app, pilot)
        await pilot.pause()
        widgets = app.query_one(ConversationView).messages()
        kinds = [type(w).__name__ for w in widgets]
        assert kinds == ["UserMessage", "ActionBlock", "AnswerMessage", "NoteLine",
                         "UserMessage", "AnswerMessage", "NoteLine"], kinds
        rows = [(w.region.y, w.region.height) for w in widgets]
        for (y, h), (next_y, _), kind in zip(rows, rows[1:], kinds[1:]):
            gap = next_y - (y + h)
            assert gap == (1 if kind == "UserMessage" else 0), (kinds, rows)  # one blank row only before a question
        notes = [w for w in widgets if isinstance(w, NoteLine)]
        assert all(n.region.height == 1 for n in notes)  # tokens line is one row

    run_app(app, check)


# ------------------------------------------------------------ T9.2 logo animation
def test_tui_gif_frames_skip_empty_frames_and_keep_size():
    pytest.importorskip("PIL")
    frames = gif_frames(LOGO_GIF)
    assert len(frames) == 61  # 63 frames in m_logo.gif, frame 0 and the last are empty
    for lines, seconds in frames:
        assert len(lines) == LOGO_CELLS[1] and all(len(line) == LOGO_CELLS[0] for line in lines)
        assert seconds > 0
    assert any(line.plain.strip() for line in frames[0][0])  # the first frame shown is not empty


def test_tui_reduced_motion_flag_from_env():
    assert reduced_motion_from_env({"CHAMPION_TUI_REDUCED_MOTION": "1"})
    assert reduced_motion_from_env({"CHAMPION_TUI_REDUCED_MOTION": "yes"})
    assert not reduced_motion_from_env({"CHAMPION_TUI_REDUCED_MOTION": "0"})
    assert not reduced_motion_from_env({})


def make_logo_app(tmp_path, model, **logo):
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    (folder / "config.yaml").write_text("llm:\n  model_id: test-model\n")
    runtime = ChampionRuntime(load_config(folder / "config.yaml", env={}, cwd=tmp_path), model=model)
    return ChampionApp(runtime, clock=lambda: FIXED, **logo)


async def wait_entered(model, timeout: float = 5.0) -> None:
    for _ in range(int(timeout / 0.05)):
        if model.entered:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("model not called")


def test_tui_logo_animates_only_while_busy(tmp_path):
    pytest.importorskip("PIL")
    model = SlowModel()
    app = make_logo_app(tmp_path, model, logo_path=LOGO_PNG, logo_gif=LOGO_GIF, reduced_motion=False)

    async def check(app, pilot):
        logo = app.query_one(LogoState)
        still = [line.plain for line in logo.lines()]
        await asyncio.sleep(0.4)
        assert logo.state == "idle" and not logo.animating and logo.frames_shown == 0  # idle: no timer
        await send(app, pilot, "slow question")
        await wait_entered(model)
        assert logo.state == "thinking" and logo.animating
        await asyncio.sleep(0.8)
        assert logo.frames_shown > 0
        assert [line.plain for line in logo.lines()] != still or logo.frame > 0  # a GIF frame, not the PNG
        await pilot.press("ctrl+c")
        await wait_turn(app, pilot, timeout=5)
        assert logo.state == "idle" and not logo.animating and logo.frame == 0
        assert [line.plain for line in logo.lines()] == still  # back to the still PNG
        shown = logo.frames_shown
        await asyncio.sleep(0.4)
        assert logo.frames_shown == shown  # stopped

    run_app(app, check)


def test_tui_working_is_faster_than_thinking():
    pytest.importorskip("PIL")
    logo = LogoState(LOGO_PNG, LOGO_GIF)
    logo.set_reactive(LogoState.state, "thinking")  # not mounted: set without the watcher (no timer)
    slow = logo._delay()
    logo.set_reactive(LogoState.state, "working")
    fast = logo._delay()
    assert fast < slow


def test_tui_reduced_motion_keeps_still_logo(tmp_path):
    pytest.importorskip("PIL")
    model = SlowModel()
    app = make_logo_app(tmp_path, model, logo_path=LOGO_PNG, logo_gif=LOGO_GIF, reduced_motion=True)

    async def check(app, pilot):
        logo = app.query_one(LogoState)
        still = [line.plain for line in image_lines(LOGO_PNG)]
        await send(app, pilot, "slow question")
        await wait_entered(model)
        await asyncio.sleep(0.5)
        assert logo.state == "thinking" and not logo.animating and logo.frames_shown == 0
        assert [line.plain for line in logo.lines()] == still
        assert app.ui_state.runtime_status == "thinking"  # the state is still followed
        await pilot.press("ctrl+c")
        await wait_turn(app, pilot, timeout=5)

    run_app(app, check)


def test_tui_text_logo_pulses_without_image_files(tmp_path):
    model = SlowModel()
    app = make_logo_app(tmp_path, model, logo_path=None, logo_gif=None, reduced_motion=False)

    async def check(app, pilot):
        logo = app.query_one(LogoState)
        assert not logo.uses_image and logo.frame_count == 0 and logo.animates
        await send(app, pilot, "slow question")
        await wait_entered(model)
        await asyncio.sleep(1.0)  # thinking: one step every 0.45 s
        assert logo.frames_shown >= 1
        await pilot.press("ctrl+c")
        await wait_turn(app, pilot, timeout=5)
        assert not logo.animating

    run_app(app, check)


def delete_outputs(*after):
    """Orchestrator -> Linux -> shell_run rm old.k (needs approval), then the given answers."""
    return [tool_call("linux_coder_agent", {"input": "delete old.k"}, call_id="o1"),
            tool_call("shell_run", {"argv": ["rm", "old.k"]}, call_id="s1"), *after]


async def wait_dialog(app, pilot, timeout: float = 10.0) -> ApprovalScreen:
    for _ in range(int(timeout / 0.05)):
        if isinstance(app.screen, ApprovalScreen):
            await pilot.pause()
            return app.screen
        await asyncio.sleep(0.05)
    raise AssertionError("approval dialog did not open")


async def answer_dialog(pilot, screen, key: str) -> None:
    await asyncio.sleep(ARM_SECONDS + 0.1)  # after the guard time
    await pilot.press(key)
    await pilot.pause()


def test_tui_failed_block_stays_open_and_three_indent_levels(tmp_path):
    model = FakeModel([])
    app = make_app(tmp_path, model)

    async def check(app, pilot):
        await send(app, pilot, "hello")
        await wait_turn(app, pilot)
        [block] = items(app, ActionBlock)
        assert block.header.startswith("✗ Failed") and block.expanded  # failure stays open
        # three levels as the core formats them: orchestrator, specialist, sub-agent of a group
        demo = ActionBlock()
        for agent in ("Champion", "Linux", "PyDyna/Keyword"):
            event = ToolEvent("start", agent, "t", "{}")
            demo.add(format_event(event), event)
        indents = [len(line) - len(line.lstrip()) for line in demo.plain_lines]
        assert indents[0] < indents[1] < indents[2], demo.plain_lines
        assert "[PyDyna/Keyword]" in demo.plain_lines[2]
        demo.finish("ok", 1.0)
        assert demo.header.startswith("✓ Completed · Linux + PyDyna/Keyword · 3 tool calls")

    run_app(app, check)


def test_tui_approval_yes_runs_the_command(tmp_path):
    model = FakeModel(delete_outputs(text("deleted old.k"), text("Deleted old.k.")))
    app = make_app(tmp_path, model, level="1.2")
    (tmp_path / "old.k").write_text("x")

    async def check(app, pilot):
        await send(app, pilot, "delete old.k")
        screen = await wait_dialog(app, pilot)
        assert "rm old.k" in screen.request.describe()  # the core's own approval text is shown
        assert screen.focused is screen.query_one("#no")  # focus starts on No
        assert app.ui_state.runtime_status == "waiting for approval"
        app.refresh_state()  # the refresh timer works while the dialog is open
        await answer_dialog(pilot, screen, "y")
        await wait_turn(app, pilot)
        [block] = items(app, ActionBlock)
        assert any(line == "approved" for line in block.plain_lines), block.plain_lines
        assert not any("BLOCKED" in line for line in block.plain_lines), block.plain_lines

    run_app(app, check)
    assert not (tmp_path / "old.k").exists()  # yes: the command ran


def test_tui_approval_no_ends_turn_with_fixed_answer_and_early_keys_ignored(tmp_path):
    model = FakeModel(delete_outputs())  # after a no the model is not called again (no output left)
    app = make_app(tmp_path, model, level="1.2")
    (tmp_path / "old.k").write_text("x")
    asked = []
    original = app.show_approval
    app.show_approval = lambda request: (asked.append(request), original(request))

    async def check(app, pilot):
        await send(app, pilot, "delete old.k")
        screen = await wait_dialog(app, pilot)
        await pilot.press("y", "enter")  # typed at once: inside the guard time, not an answer
        assert isinstance(app.screen, ApprovalScreen) and screen.ignored >= 1
        await answer_dialog(pilot, screen, "escape")  # Esc = No
        await wait_turn(app, pilot)
        [block] = items(app, ActionBlock)
        assert block.header.startswith("✗ Not approved") and block.expanded
        assert "not approved; nothing was run" in block.plain_lines
        assert [a.message for a in items(app, AnswerMessage)][-1].startswith(DECLINED_ANSWER)
        assert len(asked) == 1  # not asked again in this turn
        assert app.query_one(LogoState).state == "idle"

    run_app(app, check)
    assert (tmp_path / "old.k").exists()  # no: nothing was deleted


def test_tui_ctrl_c_during_approval_answers_no_and_stops(tmp_path):
    model = FakeModel(delete_outputs())
    app = make_app(tmp_path, model, level="1.2")
    (tmp_path / "old.k").write_text("x")

    async def check(app, pilot):
        await send(app, pilot, "delete old.k")
        await wait_dialog(app, pilot)
        await pilot.press("ctrl+c")
        await wait_turn(app, pilot)
        assert not isinstance(app.screen, ApprovalScreen)
        [block] = items(app, ActionBlock)
        assert block.expanded and block.header.startswith(("■ Stopped", "✗ Not approved")), block.header
        assert app.is_running and not app.query_one(ChatInput).disabled

    run_app(app, check)
    assert (tmp_path / "old.k").exists()
