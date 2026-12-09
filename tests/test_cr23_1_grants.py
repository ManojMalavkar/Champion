"""CR-23.1 (T1.5a U4, 9 Dec 2026): grants have an optional end and a session-only form; an ended grant gives
no right (fail closed); /access list shows the lifetime; /access remove revokes at once; saved grants without an
end keep today's behaviour."""

from datetime import datetime, timedelta

import pytest
import yaml

from champion import access_commands as ac
from champion.execution.approval import WARNINGS
from champion.policy.access import AccessError, Folder, apply_entries, load_saved, make, save

NOW = datetime.now().astimezone()


@pytest.fixture
def setup(tmp_path):
    work, data = tmp_path / "work", tmp_path / "data"
    work.mkdir(), data.mkdir()
    return make("edit", "none"), work.resolve(), data.resolve()


def test_an_ended_grant_gives_no_right(setup):
    level, work, data = setup
    live = level.with_folder(data, "read", NOW + timedelta(hours=1))
    ended = level.with_folder(data, "read", NOW - timedelta(seconds=1))
    assert live.right_for(data / "x.k", work) == "read"
    assert ended.right_for(data / "x.k", work) == "none"          # falls back to "everything else": none
    assert level.with_folder(data, "read").right_for(data / "x.k", work) == "read"   # no end: as today


def test_add_with_until_and_session_and_the_list_shows_the_lifetime(setup):
    level, work, data = setup
    later = (NOW + timedelta(days=1)).replace(second=0, microsecond=0)
    level, message = ac.change(level, work, f"add {data} read until {later.isoformat(timespec='minutes')}")
    assert "until" in message and level.folders[0].until == later
    table = level.table(work)
    assert "lifetime" in table and f"until {later.isoformat(timespec='minutes')}" in table
    level2, message = ac.change(make("edit", "none"), work, f"add {data} read session")
    assert level2.folders[0].session and "for this session" in message and "session" in level2.table(work)
    assert "lifetime" not in make("edit", "none").with_folder(data, "read").table(work)   # unchanged list look


def test_an_end_in_the_past_is_refused_when_added(setup):
    level, work, data = setup
    with pytest.raises(AccessError, match="already over"):
        ac.change(level, work, f"add {data} read until 2000-01-01T00:00")


def test_save_writes_the_end_and_never_a_session_grant(setup, tmp_path):
    level, work, data = setup
    other = tmp_path / "other"
    other.mkdir()
    later = (NOW + timedelta(days=2)).replace(second=0, microsecond=0)
    level = level.with_folder(data, "read", later).with_folder(other.resolve(), "read", session=True)
    file = tmp_path / "cfg" / "access.yaml"
    save(level, file)
    saved = yaml.safe_load(file.read_text())
    assert saved["folders"] == [{"path": str(data), "right": "read", "until": later.isoformat(timespec="minutes")}]
    warnings = []
    loaded = apply_entries(make("edit", "none"), load_saved(file), work, warnings, "saved")
    assert loaded.folders[0].until == later and not warnings


def test_a_saved_grant_that_has_ended_loads_but_gives_no_right(setup):
    level, work, data = setup
    warnings = []
    loaded = apply_entries(level, {"folders": [{"path": str(data), "right": "read", "until": "2000-01-01T00:00"}]},
                           work, warnings, "saved")
    assert "expired" in warnings[0] and loaded.right_for(data / "a.key", work) == "none"
    assert "EXPIRED" in loaded.table(work)


def test_remove_revokes_at_once(setup):
    level, work, data = setup
    level = level.with_folder(data, "read")
    level, _ = ac.change(level, work, "remove 1")
    assert level.right_for(data / "a.key", work) == "none"


def test_the_permission_class_has_its_warning():
    assert "a yes covers only the scope and lifetime shown" in WARNINGS["permission"]


def test_a_folder_lifetime_label():
    f = Folder(__import__("pathlib").Path("/x"), "read")
    assert f.lifetime() == "saved" and Folder(f.path, "read", session=True).lifetime() == "session"
