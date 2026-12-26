"""T1.5a-MC-V (22 Dec 2026): fixes from Phase V M1-M4 on the user's Linux machine.

1. Contract: check results only in results.checks; misplaced ones make the schema INVALID and the history records
   no check outcome (M1: a script wrote "checks" at the top level; Champion showed VALID and 0 checks).
2. Coverage: a check that examined nothing, or less than the model has, is NOT VERIFIED with a reason; Champion
   counts the keyword lines itself (M1: 0 of 60 *PART examined was shown as a valid run).
3. Notices: the check-history line (run #N, statuses) is a mandatory result notice (chat and TUI).
Plus the reviewed read-only check script (docs/acceptance/scripts) on a small known fixture with MID 99999999."""

import hashlib
import json
import sys
from pathlib import Path

import pytest
import yaml

from champion.core import requests
from champion.core.config import load_config
from champion.memory.hook import MemoryHook
from champion.specialists.pydyna import model_run
from sandbox_mode import SANDBOX
from test_m3_scripts import context, runs
from test_t15a_mc_correction import call

REVIEWED = (Path(__file__).parents[2] / "docs" / "acceptance" / "scripts"
            / "model_check_part_material_reviewed.py").read_text()
MAIN = "*KEYWORD\n$ T1.5a-MC-V fixture\n*INCLUDE\ninc/parts.k\n*INCLUDE\ninc/mats.k\n*END\n"
PARTS = ("*PART\n$ two parts in one block, fixed width\nbody\n         1         1         1\nbracket\n"
         "         2         1         2\n*PART\nrail\n3,1,99999999\n*END\n")  # line 9: the defect
MATS = ("*MAT_ELASTIC_TITLE\nsteel\n         1  7.85e-09  210000.0       0.3\n*MAT_RIGID\n"
        "         2  7.85e-09  210000.0       0.3\n*MAT_ADD_EROSION\n  99999999\n*END\n")  # ADD_EROSION defines nothing


def make(tmp_path, memory=True, parts=PARTS, mats=MATS, main=MAIN):
    work = (tmp_path / "work").resolve()
    (work / "car" / "inc").mkdir(parents=True)
    (work / "car" / "main.k").write_text(main)
    (work / "car" / "inc" / "parts.k").write_text(parts)
    (work / "car" / "inc" / "mats.k").write_text(mats)
    (work / "model_check_part_material_reviewed.py").write_text(REVIEWED)
    data = {"llm": {"model_id": "m"},
            "execution": {"working_directory": str(work), "scripts": {"sandbox": SANDBOX, "review": False}},
            "memory": {"enabled": memory, "user_root": str(tmp_path / "user-memory")}}
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    config = load_config(tmp_path / "config" / "config.yaml", env={}, cwd=tmp_path)
    ctx = context(config, approver=lambda request: True)
    ctx.recent_model_files.append(str(work / "car" / "main.k"))
    ctx.result_notices = {}
    if memory:
        ctx.memory = MemoryHook(config, work, session_id="S1")
    ctx.user_request = "Check car/main.k: does every part reference a defined material?"
    return ctx, work


def scripted(work, name, result: dict) -> str:
    """A script that writes ``result`` (root filled in) - for the contract and coverage rules."""
    (work / name).write_text("import json\ntree = json.load(open('model_files.json'))\n"
                             f"data = json.loads({json.dumps(json.dumps(result))})\n"
                             "data['inputs'] = {'model': tree['root']}\n"
                             "json.dump(data, open('result.json', 'w'))\n")
    return name


def run(ctx, work, script="model_check_part_material_reviewed.py"):
    return call(ctx, "run_model_script", {"path": script, "inputs": [f"model={work / 'car' / 'main.k'}"]})


def result(checks=None, top=None, results_extra=None):
    data = {"schema_version": "1.0", "script_id": "t", "status": "success", "method": "test",
            "results": {**({"checks": checks} if checks is not None else {}), **(results_extra or {})}}
    data.update(top or {})
    return data


def check(outcome="passed", coverage=None, **extra):
    c = {"id": "part-material-defined", "description": "d", "source": "user_request", "outcome": outcome, **extra}
    if coverage is not None:
        c["coverage"] = coverage
    return c


def rows(ctx, work):
    return ctx.memory.checks.runs(str(work / "car" / "main.k"))


def run_json(work):
    return json.loads((runs(work)[-1] / "run.json").read_text())


# 1. result contract ------------------------------------------------------------------------------------------

def test_top_level_checks_are_rejected_and_never_recorded_as_a_successful_check(tmp_path):
    ctx, work = make(tmp_path)
    out = run(ctx, work, scripted(work, "model_top.py", result(checks=None, top={"checks": [check()]})))
    assert "result.json: INVALID" in out and '"checks" is at the top level' in out and "results.checks" in out
    assert "result schema INVALID" in out and "Result schema: VALID" not in out
    assert ("Check history (memory): run #1 recorded - execution PASSED, result schema INVALID, engineering NOT "
            "VERIFIED, no check results recorded") in out
    [row] = rows(ctx, work)
    assert row["result_schema"] == "invalid" and row["results"] == []
    shown = requests.enforce_result_notices(ctx, "x")
    assert "result schema INVALID" in shown and "run #1 recorded" in shown


@pytest.mark.parametrize("misplaced", ["findings", "proposed_corrections"])
def test_findings_outside_the_checks_are_rejected(tmp_path, misplaced):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_misplaced.py",
                                  result(checks=[], results_extra={misplaced: [{"file": "x", "line": 1}]})))
    assert "result.json: INVALID" in out and f"results.{misplaced} is outside results.checks" in out


def test_invalid_coverage_makes_the_schema_invalid(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    bad = check(coverage={"entity": "*PART", "applicable": 1, "examined": 2})
    out = run(ctx, work, scripted(work, "model_cov.py", result(checks=[bad])))
    assert "result.json: INVALID" in out and "coverage.examined cannot be larger" in out


# 2. coverage ---------------------------------------------------------------------------------------------------

def test_vacuous_pass_with_parts_in_the_deck_is_not_verified_parsing_failure(tmp_path):
    """Phase V M1/M4: the script parsed nothing (0 *PART found) and reported passed."""
    ctx, work = make(tmp_path)
    out = run(ctx, work, scripted(work, "model_vacuous.py", result(
        checks=[check(coverage={"entity": "*PART", "applicable": 0, "examined": 0})])))
    assert "Result schema: VALID" in out and "part-material-defined [NOT_VERIFIED]" in out
    assert "coverage: examined 0 of 0 *PART; Champion's count: 2 keyword line(s)" in out
    assert "NOT VERIFIED by Champion (the script reported PASSED)" in out and "probably a parsing failure" in out
    assert "Checks: 1 (0 passed, 0 failed, 0 not applicable, 1 not verified)" in out
    assert "1 check(s): 1 not verified" in out
    [row] = rows(ctx, work)
    assert row["results"][0]["outcome"] == "not_verified"
    [decided] = run_json(work)["check_assessment"]
    assert decided["reported_outcome"] == "passed" and decided["outcome"] == "not_verified"
    assert decided["champion_count"] == 2


def test_zero_applicable_without_the_keyword_is_not_applicable(tmp_path):
    """No assumption that a model has parts: a deck without *PART is NOT APPLICABLE, not a failure."""
    ctx, work = make(tmp_path, memory=False, parts="*KEYWORD\n*NODE\n       1       0.0       0.0       0.0\n*END\n",
                     mats="*KEYWORD\n*END\n")
    out = run(ctx, work, scripted(work, "model_none.py", result(
        checks=[check(coverage={"entity": "*PART", "applicable": 0, "examined": 0})])))
    assert "part-material-defined [NOT_APPLICABLE]" in out and "the model has no *PART" in out


def test_passed_without_coverage_is_not_verified(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_nocov.py", result(checks=[check()])))
    assert "part-material-defined [NOT_VERIFIED]" in out and "no coverage reported" in out


def test_examined_fewer_than_applicable_is_not_verified(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_partial.py", result(
        checks=[check(coverage={"entity": "*PART", "applicable": 3, "examined": 1})])))
    assert "[NOT_VERIFIED]" in out and "examined 1 of 3 *PART: not every applicable entity was checked" in out


def test_fewer_entities_than_champions_keyword_count_is_not_verified(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_fewer.py", result(
        checks=[check(coverage={"entity": "*PART", "applicable": 1, "examined": 1})])))
    assert "[NOT_VERIFIED]" in out and "fewer than the 2 *PART keyword line(s) Champion counts" in out


def test_not_applicable_while_the_keyword_is_present_is_not_verified(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_na.py", result(
        checks=[check("not_applicable", coverage={"entity": "*PART", "applicable": 0, "examined": 0})])))
    assert "[NOT_VERIFIED]" in out and "reported not applicable, but the bound files have 2 *PART" in out


def test_full_coverage_pass_stays_passed(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_full.py", result(
        checks=[check(coverage={"entity": "*PART", "applicable": 3, "examined": 3})])))
    assert "part-material-defined [PASSED]" in out and "by Champion" not in out


def test_keyword_counts_reads_keyword_lines_only(tmp_path):
    deck = tmp_path / "d.k"
    deck.write_text("*KEYWORD\n$*PART in a comment\n*part\nx\n*PART_INERTIA\n*MAT_RIGID_TITLE\nt\n"
                    "*MAT_ELASTIC\n *PART not in column 1\n*SECTION_SHELL_TITLE\n*SECTION_SHELL\n")
    counts = model_run.keyword_counts({str(deck)}, ["*PART", "*MAT_", "*SECTION_SHELL", "*CONTACT_"])
    assert counts == {"*PART": 1, "*MAT_": 2, "*SECTION_SHELL": 2, "*CONTACT_": 0}


def test_keyword_counts_reads_only_the_bound_files(tmp_path):
    bound, other = tmp_path / "a.k", tmp_path / "b.k"
    bound.write_text("*PART\n")
    other.write_text("*PART\n*PART\n")
    assert model_run.keyword_counts({str(bound)}, ["*PART"]) == {"*PART": 1}


# 3. notices ----------------------------------------------------------------------------------------------------

def test_history_record_and_status_are_mandatory_notices_with_library_and_engineering(tmp_path):
    ctx, work = make(tmp_path)
    run(ctx, work)
    shown = requests.enforce_result_notices(ctx, "The part check found one problem.")
    notices = shown.split("Champion's mandatory result notices (application-generated; authoritative):\n")[1]
    assert ("Check history (memory): run #1 recorded - execution PASSED, result schema VALID, engineering NOT "
            "VERIFIED, 1 check(s): 1 failed (/memory checks)") in notices
    assert "Engineering verification: NOT VERIFIED" in notices
    assert "Script library: model_check_part_material_reviewed" in notices and "NOT ACCEPTED" in notices
    assert "part-material-defined [FAILED]" in notices


def test_failed_run_history_is_a_notice_too(tmp_path):
    ctx, work = make(tmp_path)
    (work / "model_crash.py").write_text("raise SystemExit(3)\n")
    run(ctx, work, "model_crash.py")
    shown = requests.enforce_result_notices(ctx, "x")
    assert "Check history (memory): run #1 recorded - execution FAILED, result schema NOT CHECKED" in shown


def test_memory_off_adds_no_history_notice(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    run(ctx, work)
    shown = requests.enforce_result_notices(ctx, "x")
    assert "Check history" not in shown and "Engineering verification: NOT VERIFIED" in shown


def test_tui_answer_shows_the_check_history_notice(tmp_path, monkeypatch):
    """The TUI shows runtime.ask's text (as chat does): the notice block reaches the user unchanged."""
    pytest.importorskip("textual")
    sys.path.insert(0, str(Path(__file__).parents[1] / "tui"))
    from fake_model import FakeModel, text, tool_call
    from champion.tools.session_info import session_info
    from test_tui_conversation import items, make_app, run_app, send, wait_turn
    from champion.tui.conversation import AnswerMessage

    line = ("Check history (memory): run #4 recorded - execution PASSED, result schema VALID, engineering NOT "
            "VERIFIED, 1 check(s): 1 failed (/memory checks)")
    original = session_info.on_invoke_tool

    async def invoke(ctx, raw):
        requests.remember_result_notices(ctx.context, "latest-check-history", [line])
        return await original(ctx, raw)
    monkeypatch.setattr(session_info, "on_invoke_tool", invoke)
    app = make_app(tmp_path, FakeModel([tool_call("session_info"), text("One part has no material.")]))

    async def check_app(app, pilot):
        await send(app, pilot, "Check the model")
        await wait_turn(app, pilot)
        [answer] = items(app, AnswerMessage)
        assert "Champion's mandatory result notices" in answer.message and line in answer.message

    run_app(app, check_app)


# 4. the reviewed script on the known fixture ------------------------------------------------------------------

def test_reviewed_script_finds_mid_99999999_with_valid_results_checks(tmp_path):
    ctx, work = make(tmp_path)
    out = run(ctx, work)
    assert "Run: PASSED" in out and "Result schema: VALID" in out
    assert "part-material-defined [FAILED] user_request: 1 finding(s), 1 proposed correction(s) (not applied)" in out
    assert "coverage: examined 3 of 3 *PART; Champion's count: 2 keyword line(s)" in out
    data = json.loads((runs(work)[-1] / "result.json").read_text())
    assert set(data) == {"schema_version", "script_id", "status", "inputs", "method", "results", "verification"}
    [c] = data["results"]["checks"]
    parts = str(work / "car" / "inc" / "parts.k")
    assert c["findings"] == [{"file": parts, "line": 9, "entity": "PART 3",
                              "observed": "MID 99999999 is not defined by any *MAT_ card in the read files"}]
    assert c["proposed_corrections"][0]["old"] == "3,1,99999999" and c["proposed_corrections"][0]["new"] == "3,1,1"
    assert data["results"]["materials_defined"] == [1, 2]  # *MAT_ADD_EROSION 99999999 defines nothing
    assert model_run.check_problems(data["results"]["checks"], {parts}) == []


def test_reviewed_script_correction_and_recheck_pass_and_link_in_history(tmp_path):
    ctx, work = make(tmp_path)
    run(ctx, work)
    parts = work / "car" / "inc" / "parts.k"
    edited = call(ctx, "model_edit", {"path": str(parts), "old_text": "3,1,99999999", "new_text": "3,1,1",
                                      "expected_sha256": hashlib.sha256(parts.read_bytes()).hexdigest()})
    assert edited.startswith("Edited ") and "correction linked to check run #1" in edited
    assert "Check history (memory): correction linked to check run #1" in requests.enforce_result_notices(ctx, "x")
    out = run(ctx, work)
    assert "part-material-defined [PASSED]" in out and "1 check(s): 1 passed" in out
    second, first = rows(ctx, work)
    assert first["results"][0]["outcome"] == "failed" and second["results"][0]["outcome"] == "passed"
    assert [l for l in second["links"] if l["kind"] == "recheck_of"] == [{"kind": "recheck_of", "ref": "1"}]


def test_reviewed_script_reports_not_verified_for_parameter_mids(tmp_path):
    ctx, work = make(tmp_path, memory=False, parts="*KEYWORD\n*PART\nrail\n3,1,&mid\n*END\n")
    out = run(ctx, work)
    assert "part-material-defined [NOT_VERIFIED]" in out and "coverage: examined 0 of 1 *PART" in out
