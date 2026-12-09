"""CR-24.6 (AM5 round 1, 9 Dec 2026): the evidence hints missed result.json records whose keyword had no "*" or
other key names; the audit filter compared UTC rows with local time as text; Champion's NOT READ line was cut
("... gives everything el")."""

import importlib.util
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("am5", ROOT / "acceptance" / "am5.py")
am5 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(am5)
MODEL = Path("/data/am5/model")
LONG = am5.LONG_NAME


def exact(hints):
    return hints[0].split(" expected")[0]


def test_dict_records_with_other_keys_and_no_star():
    rows = [{"material_id": m["id"], "keyword_type": m["keyword"].lstrip("*"), "source_file": m["file"]}
            for m in am5.EXPECTED["materials"]]
    assert exact(am5.hints({"results": {"materials": rows}}, [], MODEL)) == "materials: 6/6"


def test_list_rows_and_id_maps():
    rows = [[m["id"], m["keyword"], str(MODEL / m["file"])] for m in am5.EXPECTED["materials"]]
    assert exact(am5.hints({"results": {"table": rows}}, [], MODEL)) == "materials: 6/6"
    by_id = {str(m["id"]): {"type": m["keyword"], "file": m["file"]} for m in am5.EXPECTED["materials"]}
    assert exact(am5.hints({"results": {"materials": by_id}}, [], MODEL)) == "materials: 6/6"


def test_a_shortened_keyword_is_reported_as_such():
    rows = [{"mid": m["id"], "kw": m["keyword"].replace("_TITLE", ""), "file": m["file"]}
            for m in am5.EXPECTED["materials"]]
    hint = am5.hints({"results": {"materials": rows}}, [], MODEL)[0]
    assert hint.startswith("materials: 5/6 expected") and "6/6 with the right id and file" in hint


def test_times_with_and_without_offset():
    local = am5._aware("2026-12-09T15:00")
    assert local.tzinfo is not None and local == datetime(2026, 12, 9, 15, 0).astimezone()
    assert am5._aware("2026-12-09T14:00Z") == datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)
    assert am5._aware("2026-12-09T14:00:00.000+00:00") == am5._aware("2026-12-09T14:00Z")


def test_evidence_filters_runs_and_audit_rows_by_real_time(tmp_path):
    folder, work = tmp_path / "am5", tmp_path / "work"
    (folder / "model").mkdir(parents=True)
    now = time.time()
    for name, started in (("old", now - 7200), ("new", now)):
        run = work / "champion_runs" / name
        run.mkdir(parents=True)
        (run / "run.json").write_text(json.dumps({"tool": "run_model_script", "started": started, "script": "x.py",
                                                  "sha256": "ab" * 32, "champion_lines": []}))
    db = tmp_path / "champion.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE tool_events (id INTEGER PRIMARY KEY, session_id TEXT, ts TEXT, agent TEXT, tool TEXT, "
                "arguments TEXT, access_level TEXT, decision TEXT, reason TEXT, result_chars INTEGER, seconds REAL)")
    for label, when in (("before", now - 7200), ("after", now)):
        ts = datetime.fromtimestamp(when, timezone.utc).isoformat(timespec="milliseconds")
        con.execute("INSERT INTO tool_events (session_id, ts, agent, tool, decision, reason, arguments) "
                    "VALUES ('s', ?, 'PyDyna/Model', ?, 'allow', '', '{}')", (ts, label))
    con.commit()
    since = (datetime.now() - timedelta(hours=1)).isoformat(timespec="minutes")  # local time, no offset
    am5.evidence(folder, work, since, db)
    report = (folder / "evidence" / "AM5_EVIDENCE.md").read_text()
    assert "## Run 1: new" in report and "old" not in report.split("## Audit")[0]
    assert "PyDyna/Model | after" in report and "PyDyna/Model | before" not in report


def test_not_read_lines_are_whole(tmp_path):
    from champion.specialists.pydyna.model_files import DENIED, model_tree
    from champion.specialists.pydyna.model_run import expand
    from test_m3_scripts import context, make

    am5.make(tmp_path / "am5")
    config, work = make(tmp_path / ("a_long_working_folder_name_" * 4))
    ctx = context(config)
    ctx.level = ctx.level.with_folder((tmp_path / "am5" / "model").resolve(), "read")
    root = str((tmp_path / "am5" / "model" / "main.k").resolve())
    [denied] = [f for f in model_tree(ctx, root) if f.status == DENIED]
    assert len(denied.reason) > 200
    _, _, lines, *_ = expand(ctx, {"model": root})  # T1.5a-MC3: a 4th item (input facts)
    assert any(line.endswith(" ".join(denied.reason.split())) for line in lines)
