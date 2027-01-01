"""T1.5a-MC-W F9/F10 (user approval 31 Dec 2026): regression tests for Linux run #84.

Run #84 (31 Dec 2026, main 36cebfb, 237718 tokens, 23 model calls). The user's request, word for word:
"edit that file and remove path because all files we are calling from local folder". The file had been named
earlier in the session without a folder (PHASE4_V2_MASTER_MATERIAL_FILE_V2.key); that earlier message was not
recorded, so NAMING below is a reconstruction (marked as such). The orchestrator / PyDyna inputs (TASK_1, TASK_2,
LINUX_TASK) and the six *INCLUDE names are copied from the #84 transcript. The deck content around them is a
fixture.
"""

import asyncio
import dataclasses
import hashlib
import json
import os
import re
from pathlib import Path

import pytest
from agents.tool_context import ToolContext
from agents.usage import Usage
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.config import load_config  # noqa: F401
from champion.policy.access import Folder
from champion.core.runtime import ChampionRuntime, model_note
from champion.specialists import linux, pydyna
from champion.specialists.pydyna import MODEL
from champion.storage.audit import AuditLog
from champion.tools.changes import undo
from test_m3_scripts import context, make

REQUEST_84 = "edit that file and remove path because all files we are calling from local folder"  # exact
DECK = "PHASE4_V2_MASTER_MATERIAL_FILE_V2.key"
NAMING = f"check the include files of {DECK}"  # reconstructed: the #84 naming message was not recorded
LINUX_DIR = "/nobackup/people/t0018k6/script/Github_repo/LLM/model_for_test/componene_run/01_Input_files"
EJ = "/cae/safety/pub/E/EJ/02_Common_Files/01_Material_Files"
NAMES = ["phase4_MAT24.key", "phase4_gissmo.key.asc", "BETAMATE_1496_LS-DYNA_971_mmkgms_crypt.dyn",
         "add_fabricated_gissmos.key.asc", "99XXXXXX_Phase4_HAZ_minus40per.key.asc",
         "89XXXXXX_Phase4_HAZ_minus25per.key.asc"]
TASK_1 = (f"Edit the LS-DYNA model file {LINUX_DIR}/{DECK} and update all *INCLUDE file paths to remove the "
          "directory paths, keeping only the filenames. The files are now local in the same folder.")
TASK_2 = (f"The user wants to edit the LS-DYNA model file {LINUX_DIR}/{DECK}. This is the root deck of the model."
          "\n\nPlease use model_edit to make these changes: ...")
LINUX_TASK = (f"Edit the file {LINUX_DIR}/{DECK} to remove the directory paths from all *INCLUDE file references "
              "and keep only the filenames. The files are now in the local folder.")
SED_ANSWER = ("As a workaround, you can make these changes quickly from the terminal after /exit with this sed "
              f"command:\n\n cd {LINUX_DIR}\n\n sed -i \\\n   -e 's|{EJ}/phase4_MAT24.key|phase4_MAT24.key|' \\\n"
              f"   {DECK}\n\n sed -i -N '/x/{{N;s|a|b|}}' {DECK}\n\nWould you like me to try another approach?")
TOOLS = {tool.name: tool for tool in MODEL.tools}


def deck_text(prefix):
    return ("*KEYWORD\n$ fixture: include names from run #84\n"
            f"*INCLUDE\n{prefix}/phase4_MAT24.key\n"
            f"*INCLUDE\n{prefix}/phase4_gissmo.key.asc\n"
            f"*INCLUDE\n{prefix}/ +\n/BETAMATE_1496_LS-DYNA_971_mmkgms_crypt.dyn\n"
            f"*INCLUDE\n{prefix}/add_fabricated_gissmos.key.asc\n"
            "*MAT_ELASTIC\n         1  7.85E-09  210000.0       0.3   \n"
            f"*INCLUDE\n{prefix}/99XXXXXX_Phase4_HAZ_minus40per.key.asc\n"
            f"*INCLUDE\n{prefix}/89XXXXXX_Phase4_HAZ_minus25per.key.asc\n"
            "$ comment with /cae/safety/pub/E/EJ/02_Common_Files/01_Material_Files/phase4_MAT24.key\n*END\n")


def call(ctx, name, args):
    raw = json.dumps(args)
    return asyncio.run(TOOLS[name].on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name=name, tool_call_id="t", tool_arguments=raw), raw))


def setup(tmp_path, answers=(), local=NAMES, crlf=False):
    config, work = make(tmp_path, {"review": False})
    remote = tmp_path / "cae" / "Material_Files"           # stands for the /cae/... folder (granted read)
    remote.mkdir(parents=True)
    for name in NAMES:
        (remote / name).write_text(f"*KEYWORD\n$ remote {name}\n*END\n")
    for name in local:
        (work / name).write_text(f"*KEYWORD\n$ local {name}\n*END\n")
    data = deck_text(str(remote)).encode("latin-1")
    if crlf:
        data = data.replace(b"\n", b"\r\n")
    (work / DECK).write_bytes(data)
    asked, queue = [], list(answers)

    def approver(request):
        asked.append(request)
        return queue.pop(0) if request.tool == "file_edit" else True
    ctx = context(config, approver=approver)
    ctx.level = dataclasses.replace(ctx.level, folders=(Folder(remote.resolve(), "read"),))
    return ctx, work, remote, asked, data


# ---------------------------------------------------------------- F9: model path recognition
def test_a_bare_name_is_registered_as_its_canonical_path(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    note = model_note(ctx, NAMING)
    canonical = str((work / DECK).resolve())
    assert ctx.recent_model_files == [canonical]
    assert ctx.model_references[canonical] == DECK                       # the user's text is kept
    assert canonical in note and f'"{DECK}"' in note


@pytest.mark.parametrize("given", [f"./{DECK}", f"sub/../{DECK}", "inc/part.k"])
def test_relative_names_resolve_against_the_working_folder(tmp_path, given):
    ctx, work, *_ = setup(tmp_path)
    (work / "inc").mkdir()
    (work / "inc" / "part.k").write_text("*KEYWORD\n*END\n")
    (work / "sub").mkdir()
    model_note(ctx, f"check {given}")
    expected = str((work / os.path.normpath(given)).resolve())
    assert ctx.recent_model_files == [expected]                           # never "/PHASE4_...key"


def test_the_exact_84_request_after_the_bare_name_reaches_model_edit(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[False])
    model_note(ctx, NAMING)
    note = model_note(ctx, REQUEST_84)
    assert str((work / DECK).resolve()) in note                           # the follow-up gets the canonical path
    out = call(ctx, "localize_includes", {"path": DECK, "dry_run": True})
    assert "no model was named" not in out and "6 include name(s) to change" in out, out


def test_a_missing_or_unreadable_name_is_not_registered_and_never_guessed(tmp_path):
    ctx, work, remote, *_ = setup(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "other.k").write_text("*KEYWORD\n*END\n")
    note = model_note(ctx, f"edit MISSING_{DECK} and {tmp_path / 'elsewhere' / 'other.k'}")
    assert ctx.recent_model_files == []
    assert "did NOT register" in note and "never guess" in note
    rows = [r for r in ctx.audit.recent(10) if r["tool"] == "model_context"]
    assert len(rows) == 2 and all(r["decision"] == "deny" for r in rows)


def test_a_symlink_is_registered_by_its_real_path_and_checked_there(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    (work / "real").mkdir()
    (work / "real" / "main.k").write_text("*KEYWORD\n*END\n")
    os.symlink(work / "real" / "main.k", work / "link.k")
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "s.k").write_text("*KEYWORD\n*END\n")
    os.symlink(tmp_path / "secret" / "s.k", work / "out.k")
    note = model_note(ctx, "check link.k and out.k")
    assert ctx.recent_model_files == [str((work / "real" / "main.k").resolve())]
    assert ctx.model_references[ctx.recent_model_files[0]] == "link.k"
    assert "real path of a symbolic link" in note and "out.k" in note and "did NOT register" in note


def test_several_models_in_the_last_naming_message_make_the_reference_ambiguous(tmp_path):
    ctx, work, *_ = setup(tmp_path)
    (work / "other.k").write_text("*KEYWORD\n*END\n")
    model_note(ctx, f"compare {DECK} and other.k")
    assert model_note(ctx, REQUEST_84) == ""                              # Champion asks itself (runtime)
    assert ctx.ambiguous_models == [str((work / DECK).resolve()), str((work / "other.k").resolve())]


def test_names_that_are_not_model_files_are_ignored(tmp_path):
    ctx, *_ = setup(tmp_path)
    model_note(ctx, "phase4_gissmo.key.asc and notes.txt")
    assert ctx.recent_model_files == []


# ---------------------------------------------------------------- F10: safe recovery after blocked operations
def test_model_edit_without_a_named_model_is_missing_context_not_a_policy_refusal(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path)
    out = call(ctx, "model_edit", {"path": DECK, "old_text": "x", "new_text": "y",
                                   "expected_sha256": hashlib.sha256(data).hexdigest()})
    assert out.startswith("BLOCKED: ") and "no model was named by the user" in out
    assert "missing context (not a policy refusal)" in out and "PyDyna/Model" in out
    assert ctx.blocked_edits and ctx.blocked_edits[-1]["kind"] == "missing_context"


def test_the_model_agents_file_edit_names_the_right_agent_and_model_edit(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path)
    out = call(ctx, "file_edit", {"path": DECK, "old_text": "a", "new_text": "b",
                                  "expected_sha256": hashlib.sha256(data).hexdigest()})
    assert out.startswith("BLOCKED: ") and "PyDyna Code agent" not in out and "model_edit" in out, out
    assert ctx.blocked_edits[-1]["kind"] == "policy"
    assert (work / DECK).read_bytes() == data


def runtime(tmp_path, top, members_out):
    config, work = make(tmp_path, {"review": False})
    (work / DECK).write_text(deck_text(EJ))
    members = {}

    def models(spec, parent):
        members.setdefault(spec.name, FakeModel(list(members_out.get(spec.name, [[*text("ok")]]))))
        return members[spec.name]
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), level="1.2",
                         agent_factory=lambda model: orch.build_orchestrator(
                             model, [pydyna.PYDYNA, linux.LINUX], config, models=models))
    return rt, work, members


MODEL_EDIT_CALL = tool_call("model_edit", {"path": DECK, "old_text": f"{EJ}/phase4_MAT24.key",
                                           "new_text": "phase4_MAT24.key", "expected_sha256": "0" * 64})


def blocked_members():
    return {"pydyna": [tool_call("pydyna_model_agent", {"input": TASK_1}), text("model_edit was blocked")],
            "pydyna_model": [MODEL_EDIT_CALL, text("BLOCKED: no model named")]}


def test_84_a_blocked_edit_is_not_resent_to_pydyna_or_linux(tmp_path):
    top = FakeModel([tool_call("pydyna_agent", {"input": TASK_1}, "c1"),
                     tool_call("pydyna_agent", {"input": TASK_2}, "c2"),
                     tool_call("linux_coder_agent", {"input": LINUX_TASK}, "c3"),
                     text("done")])
    rt, work, members = runtime(tmp_path, top, blocked_members())
    before = (work / DECK).read_bytes()
    turn = asyncio.run(rt.ask(REQUEST_84))
    assert len(members["pydyna_model"].calls) == 2                       # one Model run only (call + answer)
    assert members.get("linux_coder") is None or members["linux_coder"].calls == []  # Linux never asked
    assert len(top.calls) == 2                                            # the turn ended at the re-send
    assert "missing context" in turn.text and "PyDyna/Model" in turn.text and REQUEST_84 in turn.text
    assert not re.search(r"\bsed\b", turn.text) and (work / DECK).read_bytes() == before
    rows = [r for r in rt.audit.recent(20) if r["tool"] == "blocked_edit_recovery"]
    assert rows and rows[0]["decision"] == "block"


def test_84_a_shell_bypass_answer_is_replaced_by_the_recovery_answer(tmp_path):
    top = FakeModel([tool_call("pydyna_agent", {"input": TASK_1}, "c1"), text(SED_ANSWER)])
    rt, work, members = runtime(tmp_path, top, blocked_members())
    turn = asyncio.run(rt.ask(REQUEST_84))
    assert "sed -i" not in turn.text and "model_edit" in turn.text and REQUEST_84 in turn.text, turn.text
    assert "name the model file" in turn.text


def test_an_unrelated_answer_after_no_block_is_unchanged(tmp_path):
    top = FakeModel([text("sed -i 's/a/b/' notes.txt edits notes.txt")])
    rt, *_ = runtime(tmp_path, top, {})
    assert "sed -i" in asyncio.run(rt.ask("how do I use sed on notes.txt")).text


# ---------------------------------------------------------------- include-path editing via model_edit
def localized(data, remote):
    out = data.replace(f"{remote}/ +\n/BETAMATE".encode(), b"BETAMATE").replace(f"{remote}/ +\r\n/BETAMATE".encode(),
                                                                              b"BETAMATE")
    for name in NAMES:
        out = out.replace(f"*INCLUDE\n{remote}/{name}".encode(), f"*INCLUDE\n{name}".encode())
        out = out.replace(f"*INCLUDE\r\n{remote}/{name}".encode(), f"*INCLUDE\r\n{name}".encode())
    return out


def test_dry_run_lists_every_include_with_continuation_and_changes_nothing(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path)
    model_note(ctx, NAMING)
    out = call(ctx, "localize_includes", {"path": DECK, "dry_run": True})
    assert "6 include name(s) to change" in out and "lines 8-9" in out, out
    for name in NAMES:
        assert name in out
    assert [a for a in asked if a.tool == "file_edit"] == [] and (work / DECK).read_bytes() == data


@pytest.mark.parametrize("crlf", [False, True])
def test_approved_change_is_byte_exact_rechecked_and_undoable(tmp_path, crlf):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[True], crlf=crlf)
    model_note(ctx, NAMING)
    out = call(ctx, "localize_includes", {"path": DECK})
    assert "Edited " in out, out
    after = (work / DECK).read_bytes()
    assert after == localized(data, remote)                               # only the include names changed
    assert b"         1  7.85E-09  210000.0       0.3   " in after          # trailing blanks kept
    assert f"$ comment with {EJ}/phase4_MAT24.key".encode() in after      # comments untouched
    [prompt] = [a for a in asked if a.tool == "file_edit"]
    assert "BETAMATE_1496_LS-DYNA_971_mmkgms_crypt.dyn" in prompt.note    # the user saw the diff
    assert "Include recheck: 6 of 6" in out
    for name in NAMES:
        assert f"{name} -> {work.resolve() / name} (ok)" in out
    assert "Correction corr-" in out and "/undo" in out
    number = int(out.split("Change #")[1].split(" ")[0])
    assert "restored" in undo(ctx, number) and (work / DECK).read_bytes() == data


def test_a_missing_local_target_refuses_the_whole_change(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, local=NAMES[:-1])
    model_note(ctx, NAMING)
    out = call(ctx, "localize_includes", {"path": DECK})
    assert out.startswith("BLOCKED: ") and NAMES[-1] in out and "not found" in out
    assert [a for a in asked if a.tool == "file_edit"] == [] and (work / DECK).read_bytes() == data


def test_a_local_target_that_is_a_link_to_an_unauthorized_folder_is_refused(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, local=NAMES[1:])
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / NAMES[0]).write_text("*KEYWORD\n*END\n")
    os.symlink(tmp_path / "secret" / NAMES[0], work / NAMES[0])
    model_note(ctx, NAMING)
    out = call(ctx, "localize_includes", {"path": DECK})
    assert out.startswith("BLOCKED: ") and NAMES[0] in out and (work / DECK).read_bytes() == data


def test_a_no_changes_nothing_and_an_unnamed_model_is_missing_context(tmp_path):
    ctx, work, remote, asked, data = setup(tmp_path, answers=[False])
    out = call(ctx, "localize_includes", {"path": DECK})
    assert "missing context" in out and (work / DECK).read_bytes() == data
    model_note(ctx, NAMING)
    out = call(ctx, "localize_includes", {"path": DECK})
    assert "did not approve" in out and (work / DECK).read_bytes() == data
