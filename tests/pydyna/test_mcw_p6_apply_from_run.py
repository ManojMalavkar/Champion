"""T1.5a-MC-W P6: regression tests for the Linux Delta 7 failures (29 Dec 2026).

W2 "Which earlier checks of <model> are there, and what did they propose?" and W3 "Apply only the correction
proposed by check run #16 for PID 70000072 at line 896790 of <model>, nothing else." both stopped at the 300000
token limit: check_runs gave counts only, the Model sub-agent read result.json files in 12000-character chunks
and the coordinators rewrote the apply request. Now Champion answers W2 with check_runs (correction summaries) and
applies W3 with apply_check_correction (evidence verified, then model_edit) - no model rewrites either request.
"""

import json
import shutil

from champion.specialists.pydyna import CODE, DPF_CORE, DPF_POST, KEYWORD, MODEL, apply_request, history_request
from champion.tools.changes import undo
from test_mcw_correction_history import check, make, session, sha
from test_t15a_mc_correction import call

W2 = ("Which earlier checks of /nobackup/people/t0018k6/t15a_work/mc_model/"
      "S5_700_POWERTRAIN_PROPELLAR-SHAFT_EJ-ICE-CAD1-AWD-LHD_GKN_14Dec26.k are there, and what did they propose?")
W3 = ("Apply only the correction proposed by check run #16 for PID 70000072 at line 896790 of /nobackup/people/"
      "t0018k6/t15a_work/mc_model/S5_700_POWERTRAIN_PROPELLAR-SHAFT_EJ-ICE-CAD1-AWD-LHD_GKN_14Dec26.k, nothing else.")


def hits(message):
    return [(spec.name, d.tool) for spec in (KEYWORD, CODE, DPF_POST, DPF_CORE, MODEL) for d in spec.direct_answers
            if isinstance(d.match(message), dict)]


def test_w2_and_w3_go_to_exactly_one_trusted_model_tool_with_the_users_words():
    assert hits(W2) == [("pydyna_model", "check_runs")]
    assert history_request(W2)["model"].endswith("GKN_14Dec26.k")
    assert hits(W3) == [("pydyna_model", "apply_check_correction")]
    assert apply_request(W3) == {"run": "16", "line": 896790, "entity": "70000072",
                                 "model": W3.split(" of ")[1].split(",")[0]}
    assert apply_request("Apply correction from check run #16") == {"run": "16", "line": None, "entity": None,
                                                                   "model": None}
    finals = {d.tool: d.final for d in MODEL.direct_answers}
    assert finals == {"apply_check_correction": True, "check_runs": True}  # a refusal is the answer
    assert history_request("Recheck /a/main.k and compare with the earlier checks") is None  # more work: models
    assert apply_request("Do not apply the correction from check run #16") is None


def test_w2_check_runs_lists_concise_correction_summaries(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    ctx2, _ = session(config, work, "S2")  # another session (restart)
    out = call(ctx2, "check_runs", {"model": str(work / "car" / "main.k")})
    assert "#1 parts.k:" in out and "PART 2" in out and "99 -> 1 (proposed)" in out, out
    assert "apply_check_correction(run, line)" in out and len(out) < 3000


def test_check_result_is_compact_and_raw_result_json_reads_are_refused(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    out = call(ctx, "check_result", {"run": "1"})
    assert "evidence verified" in out and "part-material-defined [FAILED] 1 finding(s)" in out, out
    assert "parts.k:" in out and "99 -> 1 (proposed)" in out
    [folder] = [p for p in (work / "champion_runs").iterdir() if p.is_dir()]
    read = call(ctx, "filesystem_read", {"path": str(folder / "result.json")})
    assert "BLOCKED" in read and "check_result" in read
    assert ctx.audit.recent(1)[0]["decision"] in ("deny", "block")


def test_w3_applies_the_one_correction_through_model_edit_with_one_approval_audit_and_undo(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    parts = work / "car" / "inc" / "parts.k"
    before = parts.read_text()
    ctx2, asked = session(config, work, "S2", request="Apply correction from check run #1", answers=[True])
    ctx2.recent_model_files.clear()  # the user named only the run, not the model
    out = call(ctx2, "apply_check_correction", {"run": "1"})
    assert "Correction from check run #1" in out and "Edited " in out, out
    assert "Check history (memory): correction linked to check run #1" in out
    assert "2,1,1" in parts.read_text() and "2,1,99" not in parts.read_text()
    assert [a.tool for a in asked] == ["file_edit"]                      # the model_edit approval, once
    assert ctx2.recent_model_files == []                                  # the run's root was added for that call only
    [record] = ctx2.memory.checks.corrections(str(work / "car" / "main.k"))
    assert record["source_run"] == 1 and record["source_check"] == "part-material-defined"
    assert any(r["tool"] == "file_edit" for r in ctx2.audit.recent(10))
    undo(ctx2)
    assert parts.read_text() == before


def test_w3_rejected_changes_nothing(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    parts = work / "car" / "inc" / "parts.k"
    before = sha(parts)
    ctx2, asked = session(config, work, "S2", answers=[False])
    out = call(ctx2, "apply_check_correction", {"run": "1", "line": 7})
    assert sha(parts) == before and len(asked) == 1, out
    assert ctx2.memory.checks.corrections(str(work / "car" / "main.k")) == []


def blocked(ctx, args, words, asked):
    out = call(ctx, "apply_check_correction", args)
    assert out.startswith("BLOCKED:") and words in out and "Nothing was changed" in out, out
    assert asked == []                                                    # refused before anything is asked
    assert ctx.audit.recent(1)[0]["decision"] == "deny"
    return out


def test_fail_closed_on_missing_changed_or_ambiguous_evidence(tmp_path):
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    [folder] = [p for p in (work / "champion_runs").iterdir() if p.is_dir()]
    parts = work / "car" / "inc" / "parts.k"
    ctx2, asked = session(config, work, "S2")
    blocked(ctx2, {"run": "7"}, "not in your check history", asked)
    blocked(ctx2, {"run": "1", "line": 999}, "0 of its 1 proposed corrections match", asked)
    blocked(ctx2, {"run": "1", "entity": "5"}, "0 of its 1 proposed corrections match", asked)
    blocked(ctx2, {"run": "1", "model": str(work / "other.k")}, "not ", asked)
    result = folder / "result.json"
    saved = result.read_text()
    result.write_text(saved.replace('"reason"', '"reason "'))
    blocked(ctx2, {"run": "1"}, "result.json changed since it was recorded", asked)
    result.write_text(saved)
    shutil.move(str(folder), str(tmp_path / "moved"))
    blocked(ctx2, {"run": "1"}, "evidence is missing", asked)
    shutil.move(str(tmp_path / "moved"), str(folder))
    parts.write_text(parts.read_text() + "$ comment\n")
    blocked(ctx2, {"run": "1"}, "the model changed since check run #1", asked)


def test_ambiguous_run_with_several_corrections_needs_the_line(tmp_path):
    config, work = make(tmp_path)
    parts = work / "car" / "inc" / "parts.k"
    parts.write_text(parts.read_text().replace("*END\n", "*PART\nshaft\n3,1,98\n*END\n"))
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    ctx2, asked = session(config, work, "S2", answers=[True])
    out = blocked(ctx2, {"run": "1"}, "2 of its 2 proposed corrections match", asked)
    assert "exactly one correction per request" in out and "PART 3" in out
    assert "Edited " in call(ctx2, "apply_check_correction", {"run": "1", "entity": "3"})
    assert "3,1,1" in parts.read_text() and "2,1,99" in parts.read_text()


def test_old_value_at_the_line_must_be_the_recorded_one(tmp_path, monkeypatch):
    from champion.specialists.pydyna import check_apply
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    ctx2, asked = session(config, work, "S2")
    monkeypatch.setattr(check_apply, "_read_lines", lambda path, start, count: ["2,1,77"])
    blocked(ctx2, {"run": "1"}, "is not the old value check run #1 recorded", asked)


def test_memory_off_run_numbers_fail_closed(tmp_path):
    config, work = make(tmp_path, memory=False)
    ctx, asked = session(config, work, "S1")
    check(ctx, work)
    asked.clear()
    blocked(ctx, {"run": "1"}, "memory is off", asked)


def test_model_edit_stays_the_only_model_writer():
    names = [t.name for t in MODEL.tools]
    assert names.count("model_edit") == 1 and "apply_check_correction" in names and "check_result" in names
    import inspect
    from champion.specialists.pydyna import check_apply
    source = inspect.getsource(check_apply)
    assert "model_edit.on_invoke_tool" in source
    assert "open(path, \"rb\")" in source and "\"wb\"" not in source and ".write(" not in source


def test_champion_chooses_the_tool_itself_before_any_model_sees_w2_or_w3(tmp_path):
    from champion.agents.orchestrator import direct_choice, direct_entries
    from champion.specialists.pydyna import PYDYNA
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    entries = direct_entries([PYDYNA])
    for message, tool in ((W2, "check_runs"), (W3, "apply_check_correction")):
        agent, chosen, arguments = direct_choice(message, entries, {PYDYNA.tool_name}, ctx)
        assert (agent, chosen.name) == ("PyDyna/Model", tool), (agent, chosen.name)
        assert arguments["model"].endswith("GKN_14Dec26.k")
