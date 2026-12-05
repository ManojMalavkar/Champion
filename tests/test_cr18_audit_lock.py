"""CR-18: a locked audit database never crashes Champion and never lets an action run unaudited.

Linux 2 Dec 2026: `champion chat` crashed in turn_summary -> AuditLog.change_count() and the TUI in
session_changes(), both with sqlite3.OperationalError: database is locked (shared NFS database)."""

import asyncio
import sqlite3

import pytest
from agents import RunContextWrapper
from fake_model import FakeModel, text

from champion.chat import answer
from champion.core.config import ConfigError, load_config
from champion.core.context import ChampionContext
from champion.core.runtime import ChampionRuntime
from champion.storage.audit import BUSY_WARNING, START_WARNING, AuditBusy, AuditLog
from champion.tools.guard import ToolError, run_guarded_async


@pytest.fixture
def config(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n"
        f"storage:\n  audit_db: '{tmp_path / 'champion.db'}'\n  lock_timeout_seconds: 0.1\n")
    return load_config(tmp_path / "cfg" / "config.yaml", env={}, cwd=tmp_path)


def audit(tmp_path):
    return AuditLog(tmp_path / "champion.db", lock_timeout=0.1, retries=2, pause=0.01)


class Holder:
    """Another session holding the database: EXCLUSIVE blocks readers and writers (rollback journal)."""

    def __init__(self, path):
        self.db = sqlite3.connect(str(path), timeout=0.1, isolation_level=None)

    def __enter__(self):
        self.db.execute("BEGIN EXCLUSIVE")
        return self

    def __exit__(self, *exc):
        self.db.execute("ROLLBACK")
        self.db.close()


def test_display_reads_give_the_last_known_value_and_a_warning_writes_fail_closed(tmp_path):
    log = audit(tmp_path)
    log.record_change(tool="file_create", action="created", path=str(tmp_path / "a.txt"))
    assert log.change_count() == 1 and len(log.session_changes()) == 1
    with Holder(tmp_path / "champion.db"):
        assert log.change_count() == 1 and [c["number"] for c in log.session_changes()] == [1]
        assert log.take_warning() == BUSY_WARNING and log.take_warning() == ""
        with pytest.raises(AuditBusy, match="locked"):
            log.writable()
        with pytest.raises(AuditBusy, match="tried 2 times"):
            log.record(tool="t", arguments={}, access_level="1.2", decision="allow")
        with pytest.raises(AuditBusy):
            log.session_changes(strict=True)
    log.record_change(tool="file_create", action="created", path=str(tmp_path / "b.txt"))  # released: works
    assert log.change_count() == 2 and len(log.recent(10)) == 0


def test_a_tool_is_not_run_while_its_audit_row_cannot_be_written(config, tmp_path):
    log = audit(tmp_path)
    context = ChampionContext.from_config(config, level="1.2", audit=log)
    ran = []

    async def action():
        ran.append(1)
        return "done"
    with Holder(tmp_path / "champion.db"):
        out = asyncio.run(run_guarded_async(RunContextWrapper(context), "filesystem_read", {"path": "x"}, action))
    assert out.startswith("ERROR: not run: audit database") and "nothing was done" in out and ran == []
    out = asyncio.run(run_guarded_async(RunContextWrapper(context), "filesystem_read", {"path": "x"}, action))
    assert out == "done" and ran == [1] and log.recent(5)[-1]["decision"] == "allow"


def test_the_chat_turn_ends_normally_with_one_note(config, tmp_path):
    log = audit(tmp_path)
    rt = ChampionRuntime(config, model=FakeModel([text("hello")]), audit=log)
    lines = []
    with Holder(tmp_path / "champion.db"):
        ok = asyncio.run(answer(rt, "Say hello.", lines.append))
    assert ok is True and any("hello" in line for line in lines)
    assert f"  Note: {BUSY_WARNING}" in lines and not any(line.startswith("Error:") for line in lines)


def test_undo_never_works_from_a_stale_list(config, tmp_path):
    from champion.tools.changes import undo
    log = audit(tmp_path)
    context = ChampionContext.from_config(config, level="1.2", audit=log)
    with Holder(tmp_path / "champion.db"):
        with pytest.raises(ToolError, match="nothing was undone"):
            undo(context)


def test_the_lock_wait_is_configured_and_checked(config, tmp_path):
    assert config.get("storage.lock_timeout_seconds") == 0.1
    rt = ChampionRuntime(config, model=FakeModel([text("x")]))
    assert rt.audit.lock_timeout == 0.1
    bad = tmp_path / "cfg" / "bad.yaml"
    bad.write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n"
                   "storage:\n  lock_timeout_seconds: 0\n")
    with pytest.raises(ConfigError, match="lock_timeout_seconds must be a number above 0"):
        load_config(bad, env={}, cwd=tmp_path)


def test_doctor_warns_while_another_process_holds_the_database(config, tmp_path):
    from champion.doctor import WARN, check_paths
    audit(tmp_path)
    with Holder(tmp_path / "champion.db"):
        row = [r for r in check_paths(config) if r.name == "Audit database"][0]
        assert row.status == WARN and "locked by another process" in row.detail
    row = [r for r in check_paths(config) if r.name == "Audit database"][0]
    assert row.status != WARN


@pytest.mark.parametrize("existing", [True, False])
def test_champion_starts_while_the_database_is_locked(config, tmp_path, existing):
    """CR-18.1 (Linux 5 Dec 2026): `champ pydyna chat` crashed in AuditLog.__init__ (CREATE TABLE) with
    AuditBusy while another process held the file; the start must go on and say so."""
    if existing:
        audit(tmp_path).close()
    with Holder(tmp_path / "champion.db"):
        log = audit(tmp_path)  # no exception
        assert log.take_warning() == START_WARNING
        assert log.change_count() == 0 and log.session_changes() == [] and log.recent(5) == []
        with pytest.raises(AuditBusy):
            log.writable()
        rt = ChampionRuntime(config, model=FakeModel([]))  # the real start path (config wait 0.1 s)
        assert rt.audit.take_warning() == START_WARNING
    log.record(tool="t", arguments={}, access_level="1.2", decision="allow")  # released: tables made, row in
    assert [r["tool"] for r in log.recent(5)] == ["t"] and log.change_count() == 0


def test_the_chat_banner_says_the_database_was_busy_at_start(config, tmp_path):
    from champion.chat import chat_loop
    with Holder(tmp_path / "champion.db"):
        rt = ChampionRuntime(config, model=FakeModel([]))

    def eof(prompt):
        raise EOFError
    lines = []
    asyncio.run(chat_loop(rt, read_line=eof, write=lines.append))
    assert f"Note: {START_WARNING}" in lines



def test_a_display_read_with_a_short_wait_does_not_block(tmp_path):
    """CR-18.2: the TUI refreshes every 2 s on its UI thread; a locked read must not wait the lock wait."""
    import time
    log = AuditLog(tmp_path / "champion.db", lock_timeout=5.0, retries=1, pause=0.01)
    log.record_change(tool="file_create", action="created", path=str(tmp_path / "a.txt"))
    assert len(log.session_changes()) == 1
    with Holder(tmp_path / "champion.db"):
        started = time.monotonic()
        assert len(log.session_changes(wait=0.05)) == 1 and log.change_count(wait=0.05) == 1
        assert time.monotonic() - started < 2.0 and log.take_warning() == BUSY_WARNING
    started = time.monotonic()
    log.record_change(tool="file_create", action="created", path=str(tmp_path / "b.txt"))  # full wait again
    assert log.change_count(wait=0.05) == 2 and time.monotonic() - started < 2.0
