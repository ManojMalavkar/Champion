"""T1.5a-B (step 10): generated test decks, reference decks, trial-run comparison and their library records."""

import hashlib
import json

from champion.specialists.pydyna import library as lib
from champion.specialists.pydyna import test_models as tm
from test_cr24_12_am5_round3 import HELPER_SCRIPT
from test_t15a_m0_model_run import call, setup


def test_generated_decks_are_reproducible_and_their_manifest_matches_the_files():
    a, b = tm.decks(), tm.decks()
    assert a == b
    deck = a["materials_v1"]
    data = {rel: t.encode() for rel, t in deck["files"].items()}
    assert deck["manifest"]["files"] == {rel: hashlib.sha256(d).hexdigest() for rel, d in sorted(data.items())}
    assert deck["manifest"]["fingerprint"] == tm.fingerprint(data)
    assert deck["manifest"]["source"] == "generated" and deck["manifest"]["generator"] == "v1"


def install_and_run(tmp_path, script=HELPER_SCRIPT, results_patch=None):
    ctx, work, model, *_ = setup(tmp_path, script=script)
    text = tm.install(ctx, "materials_v1")
    root = work / "champion_test_decks" / "v1" / "materials_v1" / "main.k"
    assert root.is_file() and "trial run" in text, text
    return ctx, work, call(ctx, "extract_materials.py", [f"model={root}"])


def test_a_trial_run_on_a_test_deck_is_compared_and_gives_tested(tmp_path):
    ctx, work, out = install_and_run(tmp_path)
    assert "Run: PASSED" in out, out
    assert "Sandbox test: PASSED on materials_v1" in out and "materials: 4/4 exact" in out
    sha = hashlib.sha256((work / "extract_materials.py").read_bytes()).hexdigest()
    entry = lib.library_for(ctx).load("extract_materials", sha)
    assert "TESTED" in lib.states(entry) and "ENGINEERING_VERIFIED" not in lib.states(entry)  # never by generated
    assert entry["records"]["test"][0]["deck"] == "materials_v1"


def test_a_wrong_result_on_a_test_deck_fails_the_test(tmp_path):
    wrong = HELPER_SCRIPT.replace("'mid': int(field(block['cards'][0][1], 0))",
                                  "'mid': int(field(block['cards'][0][1], 0)) % 24 + 1")  # 24 -> 1: one wrong MID
    assert wrong != HELPER_SCRIPT
    ctx, work, out = install_and_run(tmp_path, script=wrong)
    assert "Sandbox test: FAILED on materials_v1" in out and "materials: 0/4 exact" in out, out
    sha = hashlib.sha256((work / "extract_materials.py").read_bytes()).hexdigest()
    assert "TESTED" not in lib.states(lib.library_for(ctx).load("extract_materials", sha))


def test_the_user_model_gives_no_test_line(tmp_path):
    ctx, work, model, *_ = setup(tmp_path, script=HELPER_SCRIPT)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "Run: PASSED" in out and "Sandbox test: PASSED" not in out and "Reference values: MATCHED" not in out
    assert "Sandbox test: NOT PERFORMED (no trial run" in out  # T1.5a-G: shown with its reason


def test_install_never_overwrites(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    tm.install(ctx, "materials_v1")
    target = work / "champion_test_decks" / "v1" / "materials_v1" / "main.k"
    target.write_text("changed\n")
    assert tm.install(ctx, "materials_v1").startswith("Not done:")
    assert tm.install(ctx, "nope").startswith("Not done: no test deck")


def reference(tmp_path, ctx, expected, tolerance=0, provenance="test bench report TB-17, 2026"):
    deck = tm.decks()["materials_v1"]
    manifest = {"name": "ref_materials", "provenance": provenance, "tolerance": tolerance,
                "fingerprint": deck["manifest"]["fingerprint"], "expected": expected, "source": "reference"}
    path = tmp_path / "ref.json"
    path.write_text(json.dumps(manifest))
    ctx.config.data.setdefault("pydyna", {})["reference_models"] = [str(path)]
    return path


def test_a_reference_deck_match_gives_a_method_level_verification(tmp_path, monkeypatch):
    # never monkeypatch.undo() here: it would also undo conftest's library-in-tmp
    ctx, work, model, *_ = setup(tmp_path, script=HELPER_SCRIPT)
    deck_files = tm.decks()["materials_v1"]
    reference(tmp_path, ctx, deck_files["manifest"]["expected"])
    tm.install(ctx, "materials_v1")
    monkeypatch.setattr(tm, "decks", lambda: {})  # the same files, but known only as a reference deck
    root = work / "champion_test_decks" / "v1" / "materials_v1" / "main.k"
    out = call(ctx, "extract_materials.py", [f"model={root}"])
    assert "Reference values: MATCHED on ref_materials (test bench report TB-17" in out, out
    sha = hashlib.sha256((work / "extract_materials.py").read_bytes()).hexdigest()
    entry = lib.library_for(ctx).load("extract_materials", sha)
    record = entry["records"]["verification"][0]
    assert record["level"] == "method" and record["recorded_by"] == "champion" and record["outcome"] == "verified"
    assert "ENGINEERING_VERIFIED" in lib.states(entry)
    assert str(lib.library_for(ctx).root).startswith(str(tmp_path))


def test_a_reference_mismatch_and_tolerances(tmp_path):
    expected = {"values": {"material_count": 5}}
    assert tm.compare(expected, {"material_count": 4}, "/m/main.k", 0)["outcome"] == "different"
    assert tm.compare(expected, {"material_count": 4.96}, "/m/main.k", 0.05)["outcome"] == "matched"
    assert tm.compare(expected, {"material_count": 4.9}, "/m/main.k", {"relative": 0.01})["outcome"] == "different"
    assert tm.compare(expected, {"material_count": float("nan")}, "/m/main.k", 1)["outcome"] == "different"
    assert tm.compare(expected, {}, "/m/main.k", 0)["outcome"] == "not_comparable"
    assert tm.compare(expected, {"material_count": True}, "/m/main.k", 1)["outcome"] == "different"


def test_incomplete_reference_manifests_are_ignored(tmp_path):
    ctx, *_ = setup(tmp_path)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"name": "x", "expected": {"values": {"a": 1}}}))
    ctx.config.data.setdefault("pydyna", {})["reference_models"] = [str(path)]
    (manifest, problem), = tm.reference_manifests(ctx)
    assert "provenance" in problem and "fingerprint" in problem and "tolerance" in problem
    assert tm.reference_problems({"reference_models": "x"}) and tm.reference_problems({}) == []
