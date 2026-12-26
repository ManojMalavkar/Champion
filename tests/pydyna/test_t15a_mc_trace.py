"""T1.5a-MC traceability in the run folder, memory on or off (user, 10 Dec 2026): run.json keeps the original
request, the package versions of the run's interpreter (CR-MC8), and the trace check -> correction -> recheck."""

import json
import sys
from importlib import metadata

from champion.engineering.context import infer_context
from champion.execution.scripts import package_versions
from champion.specialists.pydyna.library import TRACKED_PACKAGES
from test_m3_scripts import runs
from test_t15a_mc_check_memory import check, correction, make
from test_t15a_mc_correction import call


def test_the_run_folders_link_check_correction_and_recheck_without_memory(tmp_path):
    ctx, work, database = make(tmp_path, memory=False)
    ctx.user_request = "Check car/main.k for parts without a defined material and fix them."
    assert "part-material-defined [FAILED]" in check(ctx, work)
    edited = call(ctx, "model_edit", correction(work))
    assert edited.startswith("Edited ") and "Check history" not in edited  # memory off: nothing stored
    recheck = check(ctx, work)
    assert "part-material-defined [PASSED]" in recheck and "Engineering verification: NOT VERIFIED" in recheck
    first, second = (json.loads((r / "run.json").read_text()) for r in runs(work)[-2:])
    assert first["trace"] == {"recheck_of": None, "corrections_since": []}
    assert second["trace"]["recheck_of"] == first["run_folder"]
    [ref] = second["trace"]["corrections_since"]
    record = json.loads(ref)  # T1.5a-MC-W: the structured correction record
    assert record["file"] == str(work / "car" / "inc" / "parts.k") and record["change_id"] and record["source_check"]
    assert first["request"] == ctx.user_request and not database.exists()
    environment = second["environment"]
    assert environment["python"] == sys.version.split()[0]
    assert environment["packages"]["numpy"] == metadata.version("numpy")
    assert set(environment["packages"]) == set(TRACKED_PACKAGES)  # Phase R: the script library's list


def test_a_check_of_another_model_is_not_a_recheck(tmp_path):
    ctx, work, database = make(tmp_path, memory=False)
    check(ctx, work)
    other = work / "other.k"
    other.write_text((work / "car" / "main.k").read_text().replace("inc/parts.k", "car/inc/parts.k"))
    ctx.recent_model_files.append(str(other))
    call(ctx, "run_model_script", {"path": "check_part_materials.py", "inputs": [f"model={other}"]})
    assert json.loads((runs(work)[-1] / "run.json").read_text())["trace"]["recheck_of"] is None


def test_versions_of_a_missing_interpreter_are_an_error_not_an_exception(tmp_path):
    assert "error" in package_versions(str(tmp_path / "no-python"), ("numpy",))


def test_another_trusted_source_that_disagrees_is_a_conflict():
    found = infer_context("/m/main.k", "check release R06", [], extra=[("release", "R05", "confirmed identity")])
    assert found["conflicts"]["release"] == ["R06 (your request)", "R05 (confirmed identity)"]
    agreed = infer_context("/m/main.k", "check release R06", [], extra=[("release", "r06", "confirmed identity")])
    assert agreed["values"] == {"release": "R06"} and agreed["sources"]["release"] == "your request, confirmed identity"
