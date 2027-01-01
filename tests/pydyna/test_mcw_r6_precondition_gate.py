"""T1.5a-MC-W F9/F10 R6 (user approval 1 Jan 2027): a precondition refusal cannot be bypassed with model_edit.

Linux evidence f9f10_r3, session S2, answer #30: phase4_gissmo.key.asc was moved away; localize_includes refused
(dry run, then the change: "1 include target(s) ... are not usable local files"); in a second nested call from
PyDyna the Model agent made the same six edits with model_edit - including the missing target - and only the user's
n at the approval prompt stopped it. Now the refusal is recorded as a precondition refusal and model_edit (the one
model write path, also used by apply_check_correction) refuses any change of that file for the rest of the user
turn: no approval prompt, nothing changed, audited. Dry runs, other files, the next user turn and the authorized
workflows are unaffected. The record kind is given as the literal "precondition" so these tests fail (not error)
on the code before the fix.
"""

import asyncio
import hashlib
import json

from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.runtime import ChampionRuntime, model_note
from champion.policy.blocked_edits import record
from champion.specialists import linux, pydyna
from champion.storage.audit import AuditLog
from champion.tools.changes import undo
from test_mcw_f9_f10_include_paths import DECK, NAMES, NAMING, call, localized, setup

R6_REQUEST = "Edit that file and remove the path."                      # S2, answer #30, word for word
R6_TASK_1 = ("Show me the contents of the file {deck}, specifically all *INCLUDE lines and their file references. "
             "I need to see the full paths used in all *INCLUDE entries.")           # S2 line 27 (path: fixture)
R6_TASK_2 = ("Edit the file {deck} and remove the directory path from all *INCLUDE file references, leaving only the "
             "bare file names (no directory path). Just do the edit - strip every path so only the filename "
             "remains in each.")                                                       # S2 line 33 (shortened)
MISSING = NAMES[1]                                                      # phase4_gissmo.key.asc, as on Linux


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def six_edits(remote, work):
    """The Model agent's model_edit of S2 line 42 (after file_hash): one replace per include name (BETAMATE over
    its two lines)."""
    edits = []
    for name in NAMES:
        old = f"{remote}/ +\n/{name}" if name.startswith("BETAMATE") else f"{remote}/{name}"
        edits.append({"operation": "replace", "old_text": old, "new_text": name})
    return {"path": DECK, "edits": edits, "expected_sha256": sha(work / DECK)}


def gate_rows(ctx):
    return [r for r in ctx.audit.recent(50) if r["tool"] == "blocked_edit_recovery"]


def refused(ctx):
    out = call(ctx, "localize_includes", {"path": DECK, "dry_run": True})
    assert out.startswith("BLOCKED: ") and MISSING in out and "not found" in out, out
    out = call(ctx, "localize_includes", {"path": DECK})
    assert out.startswith("BLOCKED: ") and MISSING in out, out


# ---------------------------------------------------------------- tool level
def test_r6_model_edit_cannot_bypass_the_missing_target_refusal(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[True, True], local=[n for n in NAMES if n != MISSING])
    model_note(ctx, NAMING)
    refused(ctx)
    assert ctx.blocked_edits and ctx.blocked_edits[-1]["kind"] == "precondition"
    assert ctx.blocked_edits[-1]["path"] == str((work / DECK).resolve())
    out = call(ctx, "model_edit", six_edits(remote, work))
    assert out.startswith("BLOCKED: ") and "localize_includes" in out and MISSING in out, out
    assert "Nothing was changed" in out
    assert [a for a in asked if a.tool == "file_edit"] == []            # no approval prompt
    assert (work / DECK).read_bytes() == data                            # not one byte changed
    [row] = gate_rows(ctx)
    assert row["decision"] == "block" and "precondition" in row["reason"] and "localize_includes" in row["reason"]
    assert json.loads(row["arguments"])["path"] == str((work / DECK).resolve())


def test_r6_a_dry_run_of_model_edit_stays_available(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, local=[n for n in NAMES if n != MISSING])
    model_note(ctx, NAMING)
    refused(ctx)
    out = call(ctx, "model_edit", {**six_edits(remote, work), "dry_run": True})
    assert not out.startswith("BLOCKED"), out
    assert MISSING in out                                                # the diff is shown
    assert asked == [] and (work / DECK).read_bytes() == data and gate_rows(ctx) == []


def test_r6_an_unrelated_model_file_stays_editable(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[True], local=[n for n in NAMES if n != MISSING])
    (work / "OTHER.k").write_text("*KEYWORD\n*MAT_ELASTIC\n         1  7.85E-09  210000.0       0.3\n*END\n")
    model_note(ctx, f"check {DECK} and OTHER.k")
    refused(ctx)
    out = call(ctx, "model_edit", {"path": "OTHER.k", "old_text": "210000.0", "new_text": "200000.0",
                                   "expected_sha256": sha(work / "OTHER.k")})
    assert "Edited " in out, out
    assert "200000.0" in (work / "OTHER.k").read_text() and (work / DECK).read_bytes() == data
    assert [a.tool for a in asked] == ["file_edit"] and gate_rows(ctx) == []


def test_r6_the_p1_refusal_then_model_edit_in_the_same_turn_still_works(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[True])
    model_note(ctx, NAMING)
    out = call(ctx, "file_edit", {"path": DECK, "old_text": f"{remote}/phase4_MAT24.key",
                                  "new_text": "phase4_MAT24.key"})
    assert out.startswith("BLOCKED") and ctx.blocked_edits[-1]["kind"] == "policy", out
    out = call(ctx, "model_edit", {"path": DECK, "old_text": f"{remote}/phase4_MAT24.key",
                                   "new_text": "phase4_MAT24.key", "expected_sha256": sha(work / DECK)})
    assert "Edited " in out, out
    assert [a.tool for a in asked] == ["file_edit"] and gate_rows(ctx) == []
    number = int(out.split("Change #")[1].split(" ")[0])
    assert "restored" in undo(ctx, number) and (work / DECK).read_bytes() == data


def test_r6_apply_check_correction_is_gated_through_model_edit(tmp_path):
    from test_mcw_correction_history import check, make, session, sha

    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    parts = work / "car" / "inc" / "parts.k"
    before = sha(parts)
    ctx2, asked = session(config, work, "S2", request="Apply correction from check run #1", answers=[True])
    record(ctx2, "precondition", "PyDyna/Model", "localize_includes", str(parts.resolve()), "a target is missing")
    out = call(ctx2, "apply_check_correction", {"run": "1"})
    assert "BLOCKED" in out and "localize_includes" in out, out
    assert sha(parts) == before and asked == [] and gate_rows(ctx2)


# ---------------------------------------------------------------- the exact R6 turn, then the next user turn
def r6_runtime(tmp_path, top, members_out, answers):
    ctx, work, remote, asked, data = setup(tmp_path, local=[n for n in NAMES if n != MISSING])
    members = {}

    def models(spec, parent):
        members.setdefault(spec.name, FakeModel(list(members_out(work, remote).get(spec.name, [text("ok")]))))
        return members[spec.name]
    rt = ChampionRuntime(ctx.config, model=top, audit=AuditLog(), level="1.2",
                         agent_factory=lambda model: orch.build_orchestrator(
                             model, [pydyna.PYDYNA, linux.LINUX], ctx.config, models=models))
    rt.context.level = ctx.level                                          # the /cae stand-in: read
    queue = list(answers)

    def approver(request):
        asked.append(request)
        return queue.pop(0) if request.tool == "file_edit" else True
    rt.context.approver = approver
    return rt, work, remote, asked, data, members


def test_r6_exact_turn_no_prompt_no_change_then_the_next_turn_is_not_blocked(tmp_path):
    deck = f"{tmp_path / 'work' / DECK}"
    top = FakeModel([tool_call("pydyna_agent", {"input": R6_REQUEST}, "c1"), text("not done"),        # turn 1 (S2)
                     tool_call("pydyna_agent", {"input": R6_REQUEST}, "c2"), text("done")])           # turn 2

    def members_out(work, remote):
        return {"pydyna": [tool_call("pydyna_model_agent", {"input": R6_TASK_1.format(deck=deck)}, "p1"),
                           tool_call("pydyna_model_agent", {"input": R6_TASK_2.format(deck=deck)}, "p2"),
                           text("Not done."),
                           tool_call("pydyna_model_agent", {"input": R6_TASK_2.format(deck=deck)}, "p3"),
                           text("Done.")],
                "pydyna_model": [tool_call("model_files", {"path": DECK}, "m1"),
                                 tool_call("localize_includes", {"path": DECK, "dry_run": True}, "m2"),
                                 text("one include target is missing"),
                                 tool_call("localize_includes", {"path": DECK, "dry_run": False}, "m3"),
                                 tool_call("model_preview", {"path": DECK, "keyword": "*INCLUDE", "lines": 60}, "m4"),
                                 tool_call("model_edit", six_edits(remote, work), "m5"),
                                 text("edited"),
                                 tool_call("localize_includes", {"path": DECK}, "m6"),
                                 text("localized")]}
    rt, work, remote, asked, data, members = r6_runtime(tmp_path, top, members_out, answers=[True])
    turn = asyncio.run(rt.ask(R6_REQUEST.replace("that file", DECK)))
    assert [a for a in asked if a.tool == "file_edit"] == []            # no approval prompt in the R6 turn
    assert (work / DECK).read_bytes() == data                            # the deck is unchanged
    decisions = [(r["tool"], r["decision"]) for r in reversed(rt.audit.recent(80))]
    assert decisions.count(("localize_includes", "deny")) == 2
    assert ("blocked_edit_recovery", "block") in decisions and ("file_edit", "allow") not in decisions
    assert "FAILED - nothing was changed" in turn.text
    (work / MISSING).write_text(f"*KEYWORD\n$ local {MISSING}\n*END\n")   # the user fixes the problem
    turn = asyncio.run(rt.ask(f"Edit {DECK} and remove the path."))
    assert [a.tool for a in asked if a.tool == "file_edit"] == ["file_edit"]  # asked again in the new turn
    assert (work / DECK).read_bytes() == localized(data, remote), turn.text
    assert "PASSED - change #" in turn.text
