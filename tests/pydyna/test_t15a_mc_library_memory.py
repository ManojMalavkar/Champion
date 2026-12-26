"""Phase R (user, 14 Dec 2026): the script library (T1.5a-F) and the memory check history (T1.5a-MC) on together.

Ownership: the library keeps script versions and their execution / acceptance / verification evidence; memory
keeps checks, findings, corrections and rechecks. They link through the script SHA-256 and the run folder (the
execution id); neither copies the other's states. Covers check, rejected and approved correction, recheck,
undo and the original request kept across a confirmation (CR-24.2).
"""

import hashlib
import json
import re
from pathlib import Path

from champion.core.requests import begin_turn
from champion.specialists.pydyna import library as lib
from champion.tools.changes import undo
from test_t15a_mc_check_memory import check, correction, make
from test_t15a_mc_correction import PARTS, call

SCRIPT_ID = "check_part_materials"


def new_turn(ctx, text):
    """A user message as ChampionRuntime.ask starts it: begin_turn (CR-24.2/24.4) and a fresh declined set."""
    confirming = begin_turn(ctx, text)
    ctx.declined = set()  # a "no" holds only for the rest of its own turn
    return confirming


def records(library, sha):
    return json.dumps(library.load(SCRIPT_ID, sha)["records"], sort_keys=True)


def test_check_correction_recheck_and_undo_with_library_and_memory(tmp_path):
    ctx, work, database = make(tmp_path, memory=True)
    request, fix, recheck = ctx.user_request, "Apply the proposed correction to the model.", \
        "Recheck car/main.k with the same check script."
    parts = work / "car" / "inc" / "parts.k"
    new_turn(ctx, request)
    new_turn(ctx, "yes")  # the user confirms: the task is kept (CR-24.2), the check runs in this turn
    assert ctx.task_request == request and ctx.user_request == "yes"

    first = check(ctx, work)
    assert "part-material-defined [FAILED]" in first and "Engineering verification: NOT VERIFIED" in first
    assert f"Script library: {SCRIPT_ID}" in first and "Check history (memory): run #1 recorded" in first

    new_turn(ctx, fix)
    ctx.approver = lambda request: False  # the user answers no: nothing changes, nothing is linked
    rejected = call(ctx, "model_edit", correction(work))
    assert not rejected.startswith("Edited ") and "correction linked" not in rejected
    assert parts.read_text() == PARTS

    new_turn(ctx, fix)  # asked again in a new turn (the same call in the same turn is stopped, CR-24)
    ctx.approver = lambda request: True
    edited = call(ctx, "model_edit", correction(work))
    assert edited.startswith("Edited ") and "Check history (memory): correction linked to check run #1" in edited
    number = int(re.search(r"Change #(\d+)", edited).group(1))

    new_turn(ctx, recheck)
    second = check(ctx, work)
    assert "part-material-defined [PASSED]" in second and "Check history (memory): run #2 recorded" in second
    assert "Engineering verification: NOT VERIFIED" in second  # a passing recheck is still not verification

    sha = hashlib.sha256((work / "check_part_materials.py").read_bytes()).hexdigest()
    library = lib.library_for(ctx)
    entry = library.load(SCRIPT_ID, sha)
    executions = entry["records"]["execution"]
    rows = ctx.memory.checks.runs()  # newest first
    # one script version, two execution records = the two check runs; linked by SHA-256 and run folder
    assert len(library.versions(SCRIPT_ID)) == 1 and len(executions) == 2 and len(rows) == 2
    assert sorted(e["run_folder"] for e in executions) == sorted(r["run_folder"] for r in rows)
    assert {r["script_sha256"] for r in rows} == {sha}
    assert [e["passed"] for e in executions] == [True, True]
    assert "ENGINEERING_VERIFIED" not in lib.states(entry) and "ACCEPTED" not in lib.states(entry)
    assert all(r["engineering"] == "not verified" for r in rows)
    # memory keeps the check chain; the library keeps no findings or corrections
    assert {"kind": "recheck_of", "ref": str(rows[1]["id"])} in rows[0]["links"]  # + after_correction (T1.5a-MC-W)
    assert [link["kind"] for link in rows[1]["links"]] == ["correction"]
    fields = {key for kind in entry["records"].values() for record in kind for key in record}
    assert not fields & {"findings", "proposed_corrections", "corrections", "links", "recheck_of"}
    # the original request everywhere (not "yes"), and one measurement of the run's versions
    assert [r["request_text"] for r in rows] == [recheck, request]  # never "yes"
    for execution, wanted in zip(sorted(executions, key=lambda e: e["run_folder"]), (request, recheck)):
        run = json.loads((Path(execution["run_folder"]) / "run.json").read_text())
        assert run["request"] == wanted and execution["environment"] == run["environment"]
        assert run["environment"]["packages"].keys() == set(lib.TRACKED_PACKAGES)
    assert entry["requirement"] == request  # the version's requirement: the request that created it

    # undo restores the model; the evidence of both stores stays as it was
    before = records(library, sha)
    assert "restored" in undo(ctx, number) and parts.read_text() == PARTS
    assert records(library, sha) == before and len(ctx.memory.checks.runs()) == 2


def test_the_library_says_when_the_run_interpreter_has_other_versions():
    assert lib.version_difference({"python": "3.12.3", "numpy": "1.26.4"},
                                  {"python": "3.12.3", "packages": {"numpy": "2.0.1"}}) == \
        "numpy: Champion 1.26.4, run 2.0.1"
    assert lib.version_difference({"numpy": "1.26.4"}, {"packages": {"numpy": "1.26.4"}}) == ""
    assert lib.version_difference({"numpy": "1.26.4"}, {"error": "interpreter not found"}) == ""
