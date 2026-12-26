"""T1.5a-MC-W P4 (F2): coverage is compared in both directions. Champion counts *PART entities (cards), not only
keyword lines; a PASS that claims more entities than the model has is NOT VERIFIED; total / excluded (with
reasons) explain a smaller applicable count; a FAILED check stays FAILED with a coverage warning."""

from test_t15a_mc_v_contract_coverage import check, make, result, run, scripted
from champion.specialists.pydyna import model_run


def cov(**values):
    return {"entity": "*PART", **values}


def test_more_entities_than_the_model_has_is_not_verified(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_over.py", result(checks=[check(coverage=cov(applicable=4, examined=4))])))
    assert "[NOT_VERIFIED]" in out and "more than the 3 *PART" in out, out


def test_entities_of_a_multi_part_block_are_counted(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_full.py", result(checks=[check(coverage=cov(applicable=3, examined=3))])))
    assert "part-material-defined [PASSED]" in out and "3 *PART entities" in out, out


def test_exclusions_with_reasons_explain_a_smaller_applicable_count(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_excl.py", result(checks=[check(coverage=cov(
        total=3, applicable=2, examined=2, excluded=[{"reason": "rigid parts", "count": 1}]))])))
    assert "part-material-defined [PASSED]" in out and "excluded 1 (rigid parts)" in out, out


def test_exclusions_that_do_not_add_up_are_an_invalid_result(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_bad.py", result(checks=[check(coverage=cov(
        total=3, applicable=2, examined=2, excluded=[]))])))
    assert "result.json: INVALID" in out and "applicable plus excluded" in out, out


def test_total_larger_than_the_model_is_not_verified(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_total.py", result(checks=[check(coverage=cov(
        total=5, applicable=3, examined=3, excluded=[{"reason": "dummy", "count": 2}]))])))
    assert "[NOT_VERIFIED]" in out and "more than the 3 *PART" in out, out


def test_a_failed_check_with_wrong_coverage_stays_failed_with_a_warning(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    out = run(ctx, work, scripted(work, "model_failed.py", result(checks=[check(
        "failed", coverage=cov(applicable=4, examined=4),
        findings=[{"file": str(work / "car" / "inc" / "parts.k"), "line": 9, "message": "m"}])])))
    assert "part-material-defined [FAILED]" in out and "coverage warning" in out.lower(), out


def test_entity_counts_are_exact_only_for_plain_part_blocks(tmp_path):
    deck = tmp_path / "d.k"
    deck.write_text("*PART\n$ c\nbody\n1,1,1\nrail\n2,1,1\n*PART_TITLE\nx\n3,1,1\n*END\n")
    assert model_run.entity_counts({str(deck)}, ["*PART"]) == {"*PART": 3}
    deck.write_text("*PART\nbody\n1,1,1\n*PART_INERTIA\nx\n2,1,1\n1.,2.\n3.\n*END\n")
    assert model_run.entity_counts({str(deck)}, ["*PART"]) == {"*PART": None}
    assert model_run.entity_counts({str(deck)}, ["*MAT_"]) == {"*MAT_": None}


def test_an_overcount_champion_cannot_count_exactly_is_not_verified(tmp_path):
    parts = "*PART\nbody\n1,1,1\n*PART_INERTIA\nrail\n2,1,1\n1.,2.\n3.\n*END\n"
    ctx, work = make(tmp_path, memory=False, parts=parts)
    out = run(ctx, work, scripted(work, "model_over2.py", result(checks=[check(coverage=cov(applicable=3, examined=3))])))
    assert "[NOT_VERIFIED]" in out and "cannot count the entities exactly" in out, out
