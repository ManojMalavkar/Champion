"""T1.5a-MC2: structured check results in result.json - outcome, evidence in the model's own files, the AI's
interpretation apart, proposed corrections not applied, and Champion's status block that keeps script execution,
result schema and engineering verification apart."""

import json
from pathlib import Path

from champion.specialists.pydyna.model_run import check_problems
from test_t15a_m0_model_run import call, setup
from test_m3_scripts import runs

CHECK_SCRIPT = (Path(__file__).parent / "mc_missing_material_script.py").read_text()


def add_bad_part(model: Path) -> Path:
    parts = model / "parts.k"
    parts.write_text("*KEYWORD\n*PART\nbody\n1,1,2\n*PART\nbracket\n2,1,99\n*END\n")
    return parts


def script_with(results: dict) -> str:
    return ("import json\njson.dump({'schema_version': '1.0', 'status': 'success', 'inputs': {}, 'method': 'm', "
            f"'results': {results!r}}}, open('result.json', 'w'))\n")


def test_a_failed_check_with_evidence_and_the_status_block(tmp_path):
    ctx, work, model, *_ = setup(tmp_path, script=CHECK_SCRIPT)
    parts = add_bad_part(model)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "Run: PASSED" in out, out
    assert "Script execution: PASSED (exit code 0)" in out
    assert "Result schema: VALID (result.json contract 1.0)" in out
    assert "Engineering verification: NOT VERIFIED" in out
    assert "Check implementation: " in out and "extract_materials.py (SHA-256 " in out
    assert "Checks: 1 (0 passed, 1 failed, 0 not applicable, 0 not verified)" in out
    assert "part-material-defined [FAILED] user_request: 1 finding(s), 1 proposed correction(s) (not applied)" in out
    check = json.loads((runs(work)[-1] / "result.json").read_text())["results"]["checks"][0]
    assert check["findings"] == [{"file": str(parts), "line": 7, "entity": "PART 2",
                                  "observed": "mid 99 has no *MAT_ card"}]
    assert "2,1,99" in parts.read_text()                       # a proposal is never applied by the check


def test_a_clean_model_passes_and_is_still_not_engineering_verified(tmp_path):
    ctx, work, model, *_ = setup(tmp_path, script=CHECK_SCRIPT)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    # the fixture has a missing and an unauthorized include: the script says not_verified, never passed
    assert "part-material-defined [NOT_VERIFIED]" in out and "INCOMPLETE" in out
    assert "Engineering verification: NOT VERIFIED" in out


def test_evidence_in_a_file_outside_the_model_fails_the_schema(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    (model / "extra.k").write_text("*KEYWORD\n*END\n")      # readable, but not in the include tree
    finding = {"file": str(model / "extra.k"), "line": 2, "observed": "x"}
    (work / "extract_materials.py").write_text(script_with({"checks": [
        {"id": "c1", "description": "d", "source": "user_request", "outcome": "failed", "findings": [finding]}]}))
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "is not one of the model files Champion bound to the run" in out and "Run: FAILED" in out
    assert "script execution PASSED (exit code 0); result schema INVALID; engineering verification NOT VERIFIED" in out


def test_the_rules_of_a_check():
    files = {"/m/a.k"}
    ok = {"id": "c", "description": "d", "source": "checklist", "reference": "item 12", "outcome": "passed"}
    assert check_problems([ok], files) == []
    assert check_problems([{**ok, "source": "exploratory", "outcome": "not_applicable"}], files) == []
    assert "outcome must be one of" in check_problems([{**ok, "outcome": "ok"}], files)[0]
    assert "source must be one of" in check_problems([{**ok, "source": "guess"}], files)[0]
    assert "needs at least one finding" in check_problems([{**ok, "outcome": "failed"}], files)[0]
    assert "used twice" in check_problems([ok, ok], files)[0]
    fix = {"file": "/m/a.k", "line": 3, "old": "1,1,9", "new": "1,1,9", "reason": "r"}
    assert "must be strings and differ" in check_problems([{**ok, "proposed_corrections": [fix]}], files)[0]
    fix = {**fix, "new": "1,1,2", "file": "/elsewhere/b.k"}
    assert "not one of the model files" in check_problems([{**ok, "proposed_corrections": [fix]}], files)[0]
    assert "line must be a whole number" in check_problems(
        [{**ok, "outcome": "failed", "findings": [{"file": "/m/a.k", "line": -1}]}], files)[0]
    assert check_problems("x", files) == ["results.checks must be a list"]


def test_a_result_without_checks_is_unchanged(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)                    # the M0 materials script: no checks
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "Run: PASSED" in out and "Engineering verification: NOT VERIFIED" in out and "Checks:" not in out
