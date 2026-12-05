"""CR-18 TUI part: a locked audit database never crashes or freezes the TUI; the footer says it is busy.

Linux 2 Dec 2026: the TUI crashed in refresh_state -> files_affected -> AuditLog.session_changes() with
"database is locked" (another Champion session on the same NFS database)."""

import asyncio
import sqlite3
import time
from datetime import datetime

import pytest

pytest.importorskip("textual")

from fake_model import FakeModel  # noqa: E402

from champion.core.config import load_config  # noqa: E402
from champion.core.runtime import ChampionRuntime  # noqa: E402
from champion.tui.app import ChampionApp  # noqa: E402
from champion.tui.widgets import Panel  # noqa: E402

FIXED = datetime(2026, 12, 5, 11, 0, 0)


def make_runtime(tmp_path):
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    (folder / "config.yaml").write_text("llm:\n  model_id: test-model\n")
    return ChampionRuntime(load_config(folder / "config.yaml", env={}, cwd=tmp_path), model=FakeModel([]))


def test_a_locked_database_shows_busy_keeps_the_count_and_does_not_freeze(tmp_path):
    runtime = make_runtime(tmp_path)
    path = str(tmp_path / "model.k")
    runtime.audit.record_change(tool="file_edit", action="modified", path=path)
    app = ChampionApp(runtime, clock=lambda: FIXED, logo_path=None)

    async def check(app, pilot):
        busy = app.query_one("#audit-busy", Panel)
        app.refresh_state()
        assert not busy.display and "Files affected     1" in app.query_one("#context", Panel).plain
        holder = sqlite3.connect(str(runtime.audit.path), timeout=0.1, isolation_level=None)
        holder.execute("BEGIN EXCLUSIVE")
        try:
            started = time.monotonic()
            app.refresh_state()  # no exception, and not the 30 s lock wait
            assert time.monotonic() - started < 3.0
            await pilot.pause()
            assert busy.display and busy.plain == "Audit DB busy (another Champion session?)"
            assert "Files affected     1" in app.query_one("#context", Panel).plain  # the last known count
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        app.refresh_state()
        await pilot.pause()
        assert not busy.display  # gone with the lock

    async def go():
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await check(app, pilot)
    asyncio.run(go())
