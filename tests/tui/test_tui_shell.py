"""T9.1: TUI shell (Textual pilot, headless, fake model, no network)."""

import asyncio
from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("textual")

from fake_model import FakeModel  # noqa: E402
from textual.widgets import TabbedContent, TabPane, Tabs  # noqa: E402

from champion.core.config import load_config  # noqa: E402
from champion.core.runtime import ChampionRuntime  # noqa: E402
from champion.tui import resources  # noqa: E402
from champion.tui.__main__ import build_parser  # noqa: E402
from champion.tui.app import MIN_HEIGHT, MIN_WIDTH, SHORT_TABS, SMALL_HEIGHT, SMALL_WIDTH, TABS, ChampionApp  # noqa: E402
from champion.tui.logo import LOGO_CELLS, LOGO_PNG, LogoState, image_lines, text_lines  # noqa: E402
from champion.core.hooks import ToolEvent  # noqa: E402
from champion.tui.state import (AgentRow, agent_rows, apply_event, approval_done, build_state,  # noqa: E402
                                files_affected, finish_turn, mark_waiting, path_counts, start_turn)
from champion.tui.widgets import AgentUsage, ContextSummary, Panel, ResourceUsage  # noqa: E402

FIXED = datetime(2026, 11, 21, 22, 40, 12)


def make_runtime(tmp_path: Path) -> ChampionRuntime:
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    (folder / "config.yaml").write_text("llm:\n  model_id: test-model\n")
    return ChampionRuntime(load_config(folder / "config.yaml", env={}, cwd=tmp_path), model=FakeModel([]))


def run_app(app, size, check):
    async def go():
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await check(app, pilot)
    asyncio.run(go())


def text_of(app, selector) -> str:
    return app.query_one(selector, Panel).plain


def test_tui_state_counts_paths_and_unique_files(tmp_path):
    runtime = make_runtime(tmp_path)
    context = runtime.context
    read0, edit0 = path_counts(context.level)
    models = tmp_path / "models"
    models.mkdir()
    context.set_access(context.level.with_folder(models.resolve(), "edit"), "test")
    assert path_counts(context.level) == (read0 + 1, edit0 + 1)

    audit = runtime.audit
    a, b, c = (str(models / name) for name in ("a.k", "b.k", "c.k"))
    audit.record_change(tool="file_edit", action="modified", path=a)
    audit.record_change(tool="file_edit", action="modified", path=a)
    assert files_affected(audit) == 1  # two events on one file
    audit.record_change(tool="files_organize", action="renamed", path=a, new_path=b)
    assert files_affected(audit) == 1  # the rename follows the file
    audit.record_change(tool="file_create", action="created", path=c)
    state = build_state(runtime)
    assert (state.files_affected, state.read_path_count, state.edit_path_count) == (2, read0 + 1, edit0 + 1)
    assert state.llm_model == "test-model" and state.total_tokens == 0
    assert state.agents[0].name == "Champion"


def test_tui_shell_layout_tabs_footer_and_right_panel(tmp_path):
    app = ChampionApp(make_runtime(tmp_path), clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        assert [pane.id for pane in app.query(TabPane)] == [tab for tab, _ in TABS]
        tabs = app.query_one(TabbedContent)
        assert tabs.active == "conversation"
        tabs.active = "hpc"
        await pilot.pause()
        assert tabs.active == "hpc" and "track T2" in text_of(app, "#hpc-note")
        tabs.active = "conversation"
        await pilot.pause()
        assert app.query_one("#chat-input") is not None  # conversation tab kept after switching
        assert text_of(app, "#llm") == "LLM: test-model"
        assert text_of(app, "#tokens") == "Total Tokens: 0"
        assert text_of(app, "#clock") == "Current Time: 22:40:12"
        assert app.query_one("#right").display
        assert "Champion" in text_of(app, "#agents")
        assert "none started by agents" in text_of(app, "#software")
        assert "Files affected" in text_of(app, "#context")
        assert "RAM" in text_of(app, "#resources") and "Champion working folder" in text_of(app, "#resources")
        assert "Not selected  (JobID or Location)" in text_of(app, "#working-row")
        assert "Not selected  (JobID or Location)" in text_of(app, "#base-row")  # on the welcome card
        assert not app.query_one("#too-small").display
        assert not app.query("#header") and tabs.region.y == 0  # no fixed header: the tabs are the top row

    run_app(app, (140, 40), check)


def test_tui_too_small_terminal_shows_message(tmp_path):
    app = ChampionApp(make_runtime(tmp_path), clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        assert not app.query_one("#main").display
        assert app.query_one("#too-small").display
        assert f"30x8" in text_of(app, "#too-small") and f"{MIN_WIDTH}x{MIN_HEIGHT}" in text_of(app, "#too-small")

    run_app(app, (30, 8), check)


def test_tui_normal_layout_shows_right_panel_f6_toggles(tmp_path):
    # one normal layout for medium and large terminals (user, 2 Dec 2026): the panel is shown at 100 wide
    app = ChampionApp(make_runtime(tmp_path), clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        right = app.query_one("#right")
        assert right.display and not app.small_layout
        await pilot.press("f6")
        assert not right.display
        await pilot.press("f6")
        assert right.display

    run_app(app, (100, 40), check)


def test_tui_small_layout_hides_right_panel_keeps_tabs(tmp_path):
    app = ChampionApp(make_runtime(tmp_path), clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        tabs, right = app.query_one(TabbedContent), app.query_one("#right")
        tabs.active = "files"
        await pilot.pause()
        for size in ((SMALL_WIDTH - 1, 40), (140, SMALL_HEIGHT - 1), (60, 20)):
            await pilot.resize_terminal(*size)
            await pilot.pause()
            await pilot.pause()
            assert app.small_layout and app.query_one("#main").display, size
            assert not right.display, size  # only the right panel is hidden (user, 3 Dec 2026)
            assert tabs.query_one(Tabs).display and tabs.query_one(Tabs).region.y == 0, size  # tabs stay
            assert tabs.active == "files", size  # the open tab is kept
            tabs.active = "conversation"
            await pilot.pause()
            assert app.query_one("#chat-input").region.height > 0, size
            tabs.active = "files"
            await pilot.pause()
            assert app.query_one("#footer").region.height == 1, size
            await pilot.press("f6")  # nothing to toggle in the small layout
            assert not right.display, size
        await pilot.resize_terminal(SMALL_WIDTH, SMALL_HEIGHT)  # grows back: tabs and panel again
        await pilot.pause()
        await pilot.pause()
        assert not app.small_layout and tabs.query_one(Tabs).display and right.display
        assert tabs.active == "files"

    run_app(app, (140, 40), check)


def test_tui_short_tab_names_below_small_width(tmp_path):
    app = ChampionApp(make_runtime(tmp_path), clock=lambda: FIXED, logo_path=None)

    def labels(app):
        return [str(app.query_one(TabbedContent).get_tab(tab).label) for tab, _ in TABS]

    async def check(app, pilot):
        full = [label for _, label in TABS]
        short = ["Conversation", "Settings", "Paths", "Files", "History", "HPC"]
        assert labels(app) == full and [SHORT_TABS.get(t, l) for t, l in TABS] == short
        for size, expected in (((80, 22), short), ((60, 30), short), ((140, 20), full), ((140, 40), full)):
            await pilot.resize_terminal(*size)
            await pilot.pause()
            await pilot.pause()
            assert labels(app) == expected, size  # short only when narrow (a low but wide terminal keeps full)
            bar = app.query_one(TabbedContent).query_one(Tabs)
            last = app.query_one(TabbedContent).get_tab("hpc").region
            assert last.width > 0 and last.x + last.width <= bar.region.x + bar.region.width, size  # all visible

    run_app(app, (140, 40), check)


def test_tui_clock_tick_redraws_only_the_clock(tmp_path):
    times = iter([FIXED, FIXED.replace(second=13), FIXED.replace(second=14)])
    last = [FIXED]

    def clock():
        last[0] = next(times, last[0])
        return last[0]

    app = ChampionApp(make_runtime(tmp_path), clock=clock, logo_path=None)

    async def check(app, pilot):
        agents, context = app.query_one(AgentUsage), app.query_one(ContextSummary)
        before = (agents.updates, context.updates, app.query_one("#tokens", Panel).updates)
        old = text_of(app, "#clock")
        app.query_one("#footer").tick()
        assert text_of(app, "#clock") != old
        app.refresh_state()  # nothing changed in the core
        assert (agents.updates, context.updates, app.query_one("#tokens", Panel).updates) == before

    run_app(app, (140, 40), check)


def test_tui_context_panel_follows_core_changes(tmp_path):
    runtime = make_runtime(tmp_path)
    app = ChampionApp(runtime, clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        assert "Files affected     0" in text_of(app, "#context")
        runtime.audit.record_change(tool="file_edit", action="modified", path=str(tmp_path / "x.k"))
        app.refresh_state()
        assert "Files affected     1" in text_of(app, "#context")

    run_app(app, (140, 40), check)


# ------------------------------------------------------------ T9.5 right panel
def event(phase, agent, tool, preview=""):
    return ToolEvent(phase=phase, agent=agent, tool=tool, arguments="{}", result_preview=preview,
                     result_chars=len(preview), seconds=0.1)


def states(rows):
    return {row.name: (row.state, row.activity) for row in rows}


def test_tui_agent_states_follow_tool_events(tmp_path):
    rows = agent_rows(make_runtime(tmp_path)) + [AgentRow("Linux/Shell", "shell_agent", 2)]
    start_turn(rows)
    assert states(rows)["Champion"] == ("thinking", "thinking") and states(rows)["Linux"] == ("idle", "")
    apply_event(rows, event("start", "Champion", "linux_coder_agent"))
    assert states(rows)["Champion"] == ("running", "running linux_coder_agent")
    assert states(rows)["Linux"] == ("running", "running") and states(rows)["Coder"] == ("idle", "")
    apply_event(rows, event("start", "Linux", "run_command"))
    assert states(rows)["Linux"] == ("running", "running run_command")
    mark_waiting(rows, "Linux")
    assert states(rows)["Linux"] == ("waiting", "waiting for approval")
    approval_done(rows, "Linux")
    assert states(rows)["Linux"][0] == "running"
    apply_event(rows, event("end", "Linux", "run_command", "ok"))
    apply_event(rows, event("start", "Linux", "shell_agent"))  # a group member: (parent, tool)
    assert states(rows)["Linux/Shell"] == ("running", "running")
    apply_event(rows, event("end", "Linux", "shell_agent", "ERROR: no such file"))
    assert states(rows)["Linux/Shell"] == ("error", "error") and states(rows)["Linux"][0] == "running"
    apply_event(rows, event("end", "Champion", "linux_coder_agent", "done"))
    assert states(rows)["Linux"] == ("completed", "completed") and states(rows)["Champion"][0] == "thinking"
    finish_turn(rows, "ok")
    assert states(rows)["Champion"] == ("completed", "completed") and states(rows)["Coder"] == ("idle", "")
    assert states(rows)["Linux/Shell"][0] == "error"  # an ended row keeps its end
    start_turn(rows)
    apply_event(rows, event("start", "Champion", "coder_agent"))
    finish_turn(rows, "stopped")  # Ctrl+C: what was running goes back to idle
    assert states(rows)["Coder"] == ("idle", "") and states(rows)["Champion"] == ("idle", "")
    start_turn(rows)
    apply_event(rows, event("start", "Champion", "coder_agent"))
    finish_turn(rows, "error")
    assert states(rows)["Coder"][0] == "error" and states(rows)["Champion"][0] == "error"


def test_tui_agent_panel_shows_live_states(tmp_path):
    runtime = make_runtime(tmp_path)
    app = ChampionApp(runtime, clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        assert "Linux\n  idle" in text_of(app, "#agents")
        start_turn(app.ui_state.agents)
        app.tool_event(event("start", "Champion", "linux_coder_agent"))
        await pilot.pause()
        text = text_of(app, "#agents")
        assert "Champion\n  running linux_coder_agent" in text and "Linux\n  running" in text
        assert "Coder\n  idle" in text
        app.tool_event(event("end", "Champion", "linux_coder_agent", "done"))
        await pilot.pause()
        assert "Linux\n  completed" in text_of(app, "#agents")
        mark_waiting(app.ui_state.agents, "Champion")
        app.refresh_state()
        assert "Champion\n  waiting for approval" in text_of(app, "#agents")
        marks = {span.style for span in app.query_one("#agents", Panel).text.spans}
        assert "yellow" in {str(style) for style in marks}  # waiting is yellow

    run_app(app, (140, 40), check)


def test_tui_context_panel_counts_files_and_paths(tmp_path):
    runtime = make_runtime(tmp_path)
    app = ChampionApp(runtime, clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        context = runtime.context
        read0, edit0 = path_counts(context.level)
        path = str(tmp_path / "model.k")
        runtime.audit.record_change(tool="file_edit", action="modified", path=path)
        runtime.audit.record_change(tool="file_edit", action="modified", path=path)
        app.refresh_state()
        text = text_of(app, "#context")
        assert "Files affected     1" in text  # two edits of one file
        assert f"Read paths      {read0:>4}" in text and f"Edit paths      {edit0:>4}" in text
        models = tmp_path / "models"
        models.mkdir()
        context.set_access(context.level.with_folder(models.resolve(), "edit"), "test")
        app.refresh_state()
        text = text_of(app, "#context")
        assert f"Read paths      {read0 + 1:>4}" in text and f"Edit paths      {edit0 + 1:>4}" in text

    run_app(app, (140, 40), check)


def test_tui_resource_colours_follow_thresholds(tmp_path):
    runtime = make_runtime(tmp_path)
    app = ChampionApp(runtime, clock=lambda: FIXED, logo_path=None)
    meminfo = tmp_path / "meminfo"

    def ram_style(app, used_percent):
        total = 1000000
        meminfo.write_text(f"MemTotal: {total} kB\nMemAvailable: {total - used_percent * total // 100} kB\n")
        widget = app.query_one(ResourceUsage)
        widget._meminfo = meminfo
        widget.refresh_usage()
        span = widget.text.spans[0]
        assert widget.text.plain[span.start:span.end].startswith("RAM")
        return str(span.style)

    async def check(app, pilot):
        assert ram_style(app, 50) == "green"
        assert ram_style(app, 90) == "yellow"  # above 85%
        assert ram_style(app, 97) == "red"  # above 95%
        assert "Champion working folder" in text_of(app, "#resources")  # no Working path yet

    run_app(app, (140, 40), check)


def test_tui_logo_text_fallback(tmp_path):
    assert image_lines(tmp_path / "missing.png") is None
    assert image_lines(None) is None
    lines = text_lines()
    assert len(lines) == 4 and all(len(line.plain) == 8 for line in lines)
    logo = LogoState(None)
    assert not logo.uses_image and [line.plain for line in logo.lines()] == [line.plain for line in lines]
    assert not hasattr(logo, "state")  # a still logo: it does not follow the runtime state (3 Dec 2026)


def test_tui_logo_png_drawn_with_half_blocks(tmp_path):
    image_module = pytest.importorskip("PIL.Image")
    image = image_module.new("RGB", (60, 60), (255, 255, 255))
    for x in range(10, 50):
        for y in range(15, 45):
            image.putpixel((x, y), (11, 61, 255))
    path = tmp_path / "m_logo.png"
    image.save(path)
    lines = image_lines(path, 10, 4)
    assert lines is not None and len(lines) == 4
    assert all(len(line.plain) == 10 for line in lines)
    assert "▀" in "".join(line.plain for line in lines)  # white margin cropped, blue drawn
    assert LogoState(path).uses_image


def test_tui_shipped_logo_files_are_used():
    pytest.importorskip("PIL.Image")
    assert LOGO_PNG.is_file()
    logo = LogoState(LOGO_PNG)
    assert logo.uses_image
    lines = logo.lines()
    assert len(lines) == LOGO_CELLS[1] and all(len(line.plain) == LOGO_CELLS[0] for line in lines)
    assert " " in lines[-1].plain  # the gap between the M's legs is kept


def test_tui_resources_parse_and_thresholds(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       33554432 kB\nMemFree:  1 kB\nMemAvailable:   13421772 kB\n")
    ram = resources.memory_usage(meminfo)
    assert ram.total == 33554432 * 1024 and round(ram.percent) == 60
    assert resources.memory_usage(tmp_path / "none") is None
    assert resources.disk_usage(tmp_path) is not None
    assert resources.ram_level(resources.Usage(50, 100)) == "ok"
    assert resources.ram_level(resources.Usage(90, 100)) == "warning"
    assert resources.ram_level(resources.Usage(96, 100)) == "critical"
    assert resources.disk_level(resources.Usage(92, 100)) == "warning"  # 8% free
    assert resources.disk_level(resources.Usage(96, 100)) == "critical"  # 4% free
    assert resources.human(32 * 1024 ** 3) == "32.0 GB"


def test_tui_main_parser_same_start_options_as_chat():
    args = build_parser().parse_args(["--level", "1.2", "--read", "/a", "--edit", "/b", "--outside", "none"])
    assert (args.level, args.read, args.edit, args.outside) == ("1.2", ["/a"], ["/b"], "none")
