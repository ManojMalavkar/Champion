"""T1.5a-MC4 (D-MC2): every change of an engineering model file asks the user, whatever its size and whatever
the edit.approval_* thresholds; a no (or no approver: -q) changes nothing; yes keeps the change list and /undo.
Other files keep the old thresholds."""

import hashlib

import pytest

from champion.core.config import load_config
from champion.core.context import ChampionContext
from champion.policy.models import folder_has_model, is_model_file, shell_model_writes
from champion.policy.scope import PolicyDenied
from champion.storage.audit import AuditLog
from champion.tools.changes import changes_text, undo
from champion.tools.changeset import apply_change_set
from champion.tools.edit import create_file, edit_file, organize_files, write_file
from champion.tools.shell import run_shell


@pytest.fixture(autouse=True)
def _edit_engine_as_model_edit():
    """T1.5a-MC-W P1: these tests drive the edit engine on .k files the way model_edit does; generic tools are
    refused on model files (tests/test_mcw_model_write_guard.py)."""
    from champion.policy.models import model_edit_scope

    with model_edit_scope():
        yield

DECK = "*KEYWORD\n*PART\nbody\n1,1,99\n*MAT_ELASTIC\n1,7.85e-9,210000.,0.3\n*END\n"


@pytest.fixture
def env(tmp_path):
    work = (tmp_path / "work").resolve()
    (work / "model").mkdir(parents=True)
    (work / "model" / "main.k").write_text(DECK)
    (work / "notes.txt").write_text("solver: smp\n")
    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "config.yaml").write_text(  # thresholds so high that no edit would be risky: model files still ask
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n"
        "edit:\n  approval_max_deleted_lines: 100000\n  approval_min_bytes: 1000000000\n  approval_max_files: 1000\n")
    return load_config(folder / "config.yaml", env={}, cwd=tmp_path), work


def ctx(config, answer=True, asked=None):
    context = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    if answer is not None:
        context.approver = lambda request: (asked.append(request) if asked is not None else None) or answer
    return context


def test_a_one_character_model_edit_asks_and_shows_the_diff(env):
    config, work = env
    asked = []
    context = ctx(config, True, asked)
    out = edit_file(context, "model/main.k", "1,1,99", "1,1,1")
    assert out.startswith("Edited ") and (work / "model" / "main.k").read_text() == DECK.replace("1,1,99", "1,1,1")
    assert len(asked) == 1 and "every model change needs your approval" in asked[0].note
    assert "-1,1,99" in asked[0].note.replace(" ", "") and "+1,1,1" in asked[0].note.replace(" ", "")
    assert "modified" in changes_text(context)


def test_no_and_no_approver_change_nothing(env):
    config, work = env
    declined, quiet = ctx(config, False), ctx(config, None)
    with pytest.raises(PolicyDenied, match="did not approve"):
        edit_file(declined, "model/main.k", "1,1,99", "1,1,1")
    with pytest.raises(PolicyDenied, match="non-interactive"):
        edit_file(quiet, "model/main.k", "1,1,99", "1,1,1")
    assert (work / "model" / "main.k").read_text() == DECK
    assert "No changes" in changes_text(declined) and "No changes" in changes_text(quiet)


def test_yes_keeps_undo(env):
    config, work = env
    context = ctx(config)
    edit_file(context, "model/main.k", "1,1,99", "1,1,1")
    assert "restored" in undo(context)
    assert (work / "model" / "main.k").read_text() == DECK


def test_other_files_keep_the_old_thresholds(env):
    config, work = env
    asked = []
    edit_file(ctx(config, True, asked), "notes.txt", "smp", "mpp")
    assert asked == [] and (work / "notes.txt").read_text() == "solver: mpp\n"


def test_create_write_change_set_and_organize_ask(env):
    config, work = env
    asked = []
    context = ctx(config, True, asked)
    create_file(context, "model/extra.inc", "*KEYWORD\n*END\n")
    digest = hashlib.sha256(DECK.encode()).hexdigest()
    write_file(context, "model/main.k", DECK.replace("210000.", "200000."), expected_sha256=digest)
    deck = (work / "model" / "main.k").read_text()
    apply_change_set(context, "fix part", [{"path": "model/main.k", "action": "edit",
                                            "expected_sha256": hashlib.sha256(deck.encode()).hexdigest(),
                                            "edits": [{"operation": "replace", "old_text": "1,1,99",
                                                       "new_text": "1,1,1"}]}])
    organize_files(context, [{"source": "model", "destination": "model_v2"}])
    assert [a.tool for a in asked] == ["file_create", "file_write", "change_set_apply", "files_organize"]
    assert all("every model change needs your approval" in a.note for a in asked)
    assert (work / "model_v2" / "main.k").exists()
    organize_files(context, [{"source": "notes.txt", "destination": "notes_old.txt"}])
    assert len(asked) == 4  # a plain file moves without a question


def test_shell_writes_of_model_files_ask(env):
    config, work = env
    asked = []
    context = ctx(config, True, asked)
    (work / "other").mkdir()
    run_shell(context, ["cp", "notes.txt", "model/"])  # a plain file into the model folder: no model file changes
    assert asked == []
    for argv in (["touch", "model/main.k"], ["cp", "model/main.k", "other/"], ["chmod", "644", "model/main.k"],
                 ["mv", "model", "model_old"]):
        run_shell(context, argv)
    assert len(asked) == 4 and all("engineering model" in a.note for a in asked)
    with pytest.raises(PolicyDenied, match="did not approve"):
        run_shell(ctx(config, False), ["touch", "model_old/main.k"])


def test_the_model_file_rules(tmp_path):
    assert all(is_model_file(n) for n in ("a.k", "B.KEY", "c.dyn", "d.inc")) and not is_model_file("a.txt")
    (tmp_path / "m" / "deep").mkdir(parents=True)
    assert not folder_has_model(tmp_path / "m")
    (tmp_path / "m" / "deep" / "x.inc").write_text("")
    assert folder_has_model(tmp_path / "m")
    target = tmp_path / "t"
    target.mkdir()
    assert shell_model_writes("cp", [str(tmp_path / "m" / "deep" / "x.inc")], [str(target)]) == [str(target / "x.inc")]
    assert shell_model_writes("cp", [str(tmp_path / "n.txt")], [str(target)]) == []
