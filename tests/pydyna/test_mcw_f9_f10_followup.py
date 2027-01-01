"""T1.5a-MC-W F9/F10 follow-up (user approval 1 Jan 2027): references across chat turns and the trusted,
application-generated include-validation summary of localize_includes.

Linux acceptance of 78dc15b: the A3 answer only paraphrased the recheck ("the include recheck confirmed all 6 local
files exist"); the counts must come from Champion itself, after the last LLM.
"""

import asyncio
import dataclasses
import os

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.requests import begin_turn, enforce_result_notices
from champion.core.runtime import ChampionRuntime, model_note
from champion.policy.access import Folder
from champion.specialists import linux, pydyna
from test_mcw_f9_f10_include_paths import (DECK, NAMES, NAMING, REQUEST_84, AuditLog, call, localized, make,
                                           setup, undo)

HEAD = "Champion's mandatory result notices (application-generated; authoritative):"


def summary(ctx):
    return list((getattr(ctx, "result_notices", None) or {}).get("include-validation", ()))


def value(lines, label):
    [line] = [x for x in lines if x.strip().startswith(label + ":")]
    return line.split(":", 1)[1].strip()


# ---------------------------------------------------------------- 2. references across chat turns
def other(work, name="other.k"):
    (work / name).write_text("*KEYWORD\n*END\n")
    return str((work / name).resolve())


def test_a_reference_after_two_single_naming_turns_means_the_most_recent(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    second = other(work)
    model_note(ctx, NAMING)
    model_note(ctx, "list the include files of other.k")
    note = model_note(ctx, REQUEST_84)
    assert ctx.ambiguous_models == [] and second in note and str((work / DECK).resolve()) not in note


def test_a_later_unrelated_message_does_not_change_the_clear_reference(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    model_note(ctx, NAMING)
    model_note(ctx, "thanks, what does *INCLUDE_PATH do?")
    note = model_note(ctx, REQUEST_84)
    assert ctx.ambiguous_models == [] and str((work / DECK).resolve()) in note


def test_a_message_naming_two_models_and_that_file_is_ambiguous(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    other(work)
    assert model_note(ctx, f"look at {DECK} and other.k and edit that file and remove the path") == ""
    assert len(ctx.ambiguous_models) == 2


def test_one_named_model_and_that_file_in_the_same_message_is_clear(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    model_note(ctx, "list the include files of other.k")
    note = model_note(ctx, f"list the include files of {DECK} then edit that file and remove the path")
    assert ctx.ambiguous_models == [] and str((work / DECK).resolve()) in note


def test_a_link_and_its_real_file_are_one_model_not_two(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    os.symlink(work / DECK, work / "alias_deck.key")
    model_note(ctx, f"compare {DECK} and alias_deck.key")
    note = model_note(ctx, REQUEST_84)
    assert ctx.ambiguous_models == [] and str((work / DECK).resolve()) in note


def test_the_ambiguity_is_for_this_turn_only_and_a_named_file_resolves_it(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    second = other(work)
    model_note(ctx, f"compare {DECK} and other.k")
    model_note(ctx, REQUEST_84)
    assert ctx.ambiguous_models
    note = model_note(ctx, "other.k")
    assert ctx.ambiguous_models == [] and second in note
    assert ctx.ambiguous_models == [] and second in model_note(ctx, REQUEST_84)


def rt_setup(tmp_path, top, members_out, answers=()):
    config, work = make(tmp_path, {"review": False})
    remote = tmp_path / "cae" / "Material_Files"
    remote.mkdir(parents=True)
    for name in NAMES:
        (remote / name).write_text(f"*KEYWORD\n$ remote {name}\n*END\n")
        (work / name).write_text(f"*KEYWORD\n$ local {name}\n*END\n")
    from test_mcw_f9_f10_include_paths import deck_text
    data = deck_text(str(remote)).encode("latin-1")
    (work / DECK).write_bytes(data)
    members = {}

    def models(spec, parent):
        members.setdefault(spec.name, FakeModel(list(members_out.get(spec.name, [[*text("ok")]]))))
        return members[spec.name]
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), level="1.2",
                         agent_factory=lambda model: orch.build_orchestrator(
                             model, [pydyna.PYDYNA, linux.LINUX], config, models=models))
    rt.context.level = dataclasses.replace(rt.context.level, folders=(Folder(remote.resolve(), "read"),))
    asked, queue = [], list(answers)

    def approver(request):
        asked.append(request)
        return queue.pop(0) if request.tool == "file_edit" else True
    rt.context.approver = approver
    return rt, work, remote, data, members, asked


def test_an_ambiguous_follow_up_is_asked_by_champion_without_any_model_or_prompt(tmp_path):
    top = FakeModel([text("listed"), text("should not be used")])
    rt, work, remote, data, members, asked = rt_setup(tmp_path, top, {})
    other(work)
    asyncio.run(rt.ask(f"compare {DECK} and other.k"))
    calls = len(top.calls)
    turn = asyncio.run(rt.ask(REQUEST_84))
    assert len(top.calls) == calls and all(m.calls == [] for m in members.values())   # no model at all
    assert turn.usage.requests == 0 and asked == [] and (work / DECK).read_bytes() == data
    assert "Which model file do you mean?" in turn.text and DECK in turn.text and "other.k" in turn.text
    rows = [r for r in rt.audit.recent(20) if r["tool"] == "model_context" and r["decision"] == "ask"]
    assert rows and "ambiguous" in rows[0]["reason"]
    assert rt.audit.change_count() == 0


# ---------------------------------------------------------------- 3. trusted include-validation summary
def test_the_applied_change_gets_the_summary_from_the_recheck(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[True], crlf=True)
    model_note(ctx, NAMING)
    out = call(ctx, "localize_includes", {"path": DECK})
    assert "Edited " in out and (work / DECK).read_bytes() == localized(data, remote)
    lines = summary(ctx)
    assert lines[0] == f"Include validation (application-checked): {(work / DECK).resolve()}"
    assert value(lines, "include references checked").startswith("6 (include tree read again after the change")
    assert [value(lines, k) for k in ("resolved", "missing", "unauthorized", "other problems")] == ["6", "0", "0", "0"]
    number = out.split("Change #")[1].split(" ")[0]
    assert value(lines, "overall status") == f"PASSED - change #{number} applied; /undo takes it back"
    assert "restored" in undo(ctx, int(number)) and (work / DECK).read_bytes() == data   # undo unchanged


def test_missing_targets_are_counted_and_the_status_is_failed(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, local=NAMES[:-2])
    model_note(ctx, NAMING)
    assert call(ctx, "localize_includes", {"path": DECK}).startswith("BLOCKED: ")
    lines = summary(ctx)
    assert [value(lines, k) for k in ("resolved", "missing", "unauthorized", "other problems")] == ["4", "2", "0", "0"]
    assert value(lines, "include references checked").startswith("6 ")
    assert value(lines, "overall status") == "FAILED - nothing was changed" and (work / DECK).read_bytes() == data


def test_an_unauthorized_target_is_counted_as_unauthorized(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, local=NAMES[1:])
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / NAMES[0]).write_text("*KEYWORD\n*END\n")
    os.symlink(tmp_path / "secret" / NAMES[0], work / NAMES[0])
    model_note(ctx, NAMING)
    call(ctx, "localize_includes", {"path": DECK})
    lines = summary(ctx)
    assert [value(lines, k) for k in ("resolved", "missing", "unauthorized")] == ["5", "0", "1"]
    assert value(lines, "overall status").startswith("FAILED") and asked == []


@pytest.mark.parametrize("dry_run, answers, why", [(True, [], "dry run"),
                                                   (False, [False], "model_edit did not change the file")])
def test_a_dry_run_or_a_no_reports_not_changed(tmp_path, dry_run, answers, why):
    ctx, work, remote, asked, data = setup(tmp_path, answers=answers)
    model_note(ctx, NAMING)
    call(ctx, "localize_includes", {"path": DECK, "dry_run": dry_run})
    lines = summary(ctx)
    assert value(lines, "resolved") == "6" and value(lines, "overall status").startswith(f"NOT CHANGED - {why}")
    assert (work / DECK).read_bytes() == data


def test_already_local_names_are_checked_in_the_include_tree(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[True])
    model_note(ctx, NAMING)
    call(ctx, "localize_includes", {"path": DECK})
    begin_turn(ctx, "again")
    call(ctx, "localize_includes", {"path": DECK})
    lines = summary(ctx)
    assert value(lines, "resolved") == "6" and value(lines, "overall status") == \
        "PASSED - already local, nothing to change"


def test_the_summary_is_appended_after_the_llm_answer_and_a_wrong_paraphrase_does_not_change_it(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[True])
    model_note(ctx, NAMING)
    call(ctx, "localize_includes", {"path": DECK})
    final = enforce_result_notices(ctx, "Done. The include recheck confirmed 3 of 6 files (LLM paraphrase).")
    block = final.split(HEAD, 1)[1]
    assert "  resolved: 6" in block and "  missing: 0" in block and "overall status: PASSED" in block
    begin_turn(ctx, "next question")                                      # evidence of this turn only
    assert HEAD not in enforce_result_notices(ctx, "answer")


def test_end_to_end_the_follow_up_answer_carries_the_trusted_summary(tmp_path):
    top = FakeModel([tool_call("pydyna_agent", {"input": "Remove the folders of the includes of that file"}, "c1"),
                     text("All done, 5 of 6 includes resolved.")])                          # wrong on purpose
    members = {"pydyna": [text("listed"),
                          tool_call("pydyna_model_agent", {"input": "localize the includes"}),
                          text("Changed; recheck fine.")],
               "pydyna_model": [tool_call("localize_includes", {"path": DECK}), text("Changed.")]}
    rt, work, remote, data, built, asked = rt_setup(tmp_path, top, members, answers=[True])
    asyncio.run(rt.ask(NAMING))                                           # PyDyna directly (CR-16)
    turn = asyncio.run(rt.ask(REQUEST_84))
    assert len(built["pydyna_model"].calls) == 2 and built["linux_coder"].calls == []
    assert (work / DECK).read_bytes() == localized(data, remote) and len([a for a in asked if a.tool == "file_edit"]) == 1
    assert HEAD in turn.text
    block = turn.text.split(HEAD, 1)[1]
    assert "  include references checked: 6" in block and "  resolved: 6" in block and "  unauthorized: 0" in block
    assert "overall status: PASSED - change #" in block
