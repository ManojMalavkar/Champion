"""T1.5a-MC-W P1 (F8): an existing engineering-model file changes only through model_edit.

Generic editing tools (file_edit, file_write, file_create, change_set_apply) and shell commands that overwrite a
model file are refused in Champion's own code, for every agent; copies to a new place still work (with the MC4
approval), moves and deletes still ask the user and name the include relationship they break. Other files keep
their normal editing."""

import hashlib

import pytest

from champion.core.config import load_config
from champion.core.context import ChampionContext
try:
    from champion.policy.models import model_edit_scope
except ImportError:  # before MC-W (to show the defect)
    from contextlib import nullcontext as model_edit_scope
from champion.policy.scope import PolicyDenied
from champion.storage.audit import AuditLog
from champion.tools.changeset import apply_change_set
from champion.tools.edit import create_file, edit_file, organize_files, write_file
from champion.tools.shell import run_shell

DECK = "*KEYWORD\n*INCLUDE\nparts.txt\n*MAT_ELASTIC\n1,7.85e-9,210000.,0.3\n*END\n"
PARTS = "*KEYWORD\n*PART\nbody\n1,1,99\n*END\n"


@pytest.fixture
def env(tmp_path):
    work = (tmp_path / "work").resolve()
    (work / "model").mkdir(parents=True)
    (work / "model" / "main.k").write_text(DECK)
    (work / "model" / "parts.txt").write_text(PARTS)  # an include file without a model extension
    (work / "notes.txt").write_text("solver: smp\n")
    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n"
        "edit:\n  approval_max_deleted_lines: 100000\n  approval_min_bytes: 1000000000\n  approval_max_files: 1000\n")
    return load_config(folder / "config.yaml", env={}, cwd=tmp_path), work


def ctx(config, asked=None, named=None):
    context = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    context.approver = lambda request: (asked.append(request) if asked is not None else None) or True
    if named:
        context.recent_model_files.append(str(named))
    return context


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_generic_file_edit_of_a_model_is_refused_before_any_prompt(env):
    config, work = env
    asked = []
    context = ctx(config, asked)
    with pytest.raises(PolicyDenied, match="model_edit"):
        edit_file(context, "model/main.k", "210000.", "200000.")
    assert (work / "model" / "main.k").read_text() == DECK and asked == []


def test_file_write_and_file_create_of_model_files_are_refused(env):
    config, work = env
    context = ctx(config)
    with pytest.raises(PolicyDenied, match="model_edit"):
        write_file(context, "model/main.k", "*KEYWORD\n*END\n", expected_sha256=sha(work / "model" / "main.k"))
    with pytest.raises(PolicyDenied, match="model_edit"):
        create_file(context, "model/new_include.k", "*KEYWORD\n*END\n")
    assert (work / "model" / "main.k").read_text() == DECK and not (work / "model" / "new_include.k").exists()


def test_change_set_with_a_model_file_is_refused(env):
    config, work = env
    context = ctx(config)
    with pytest.raises(PolicyDenied, match="model_edit"):
        apply_change_set(context, "notes and model", [
            {"path": "notes.txt", "action": "edit", "edits": [{"operation": "replace", "old_text": "smp", "new_text": "mpp"}],
             "expected_sha256": sha(work / "notes.txt")},
            {"path": "model/main.k", "action": "edit", "edits": [{"operation": "replace", "old_text": "210000.", "new_text": "200000."}],
             "expected_sha256": sha(work / "model" / "main.k")}])
    assert (work / "model" / "main.k").read_text() == DECK and (work / "notes.txt").read_text() == "solver: smp\n"


def test_an_include_file_of_the_named_model_is_protected_whatever_its_extension(env):
    config, work = env
    context = ctx(config, named=work / "model" / "main.k")
    with pytest.raises(PolicyDenied, match="model_edit"):
        edit_file(context, "model/parts.txt", "1,1,99", "1,1,1")
    assert (work / "model" / "parts.txt").read_text() == PARTS


def test_shell_cp_over_an_existing_model_is_refused_and_a_new_copy_still_works(env):
    config, work = env
    (work / "other.k").write_text("*KEYWORD\n*END\n")
    asked = []
    context = ctx(config, asked)
    with pytest.raises(PolicyDenied, match="model_edit"):
        run_shell(context, ["cp", "other.k", "model/main.k"])
    with pytest.raises(PolicyDenied, match="model_edit"):
        run_shell(context, ["mv", "other.k", "model/main.k"])
    assert (work / "model" / "main.k").read_text() == DECK and asked == []
    run_shell(context, ["cp", "model/main.k", "copy_of_main.k"])  # a copy to a new place: allowed (MC4 asks)
    assert (work / "copy_of_main.k").read_text() == DECK and len(asked) == 1


def test_moving_an_include_file_asks_and_names_the_broken_include(env):
    config, work = env
    asked = []
    context = ctx(config, asked, named=work / "model" / "main.k")
    (work / "elsewhere").mkdir()
    organize_files(context, [{"source": "model/parts.txt", "destination": "elsewhere/parts.txt"}])
    assert len(asked) == 1 and "*INCLUDE" in asked[0].note and "main.k" in asked[0].note


def test_other_files_keep_normal_editing(env):
    config, work = env
    asked = []
    context = ctx(config, asked)
    edit_file(context, "notes.txt", "smp", "mpp")
    create_file(context, "script.py", "print(1)\n")
    assert (work / "notes.txt").read_text() == "solver: mpp\n" and asked == []  # no approval for small edits


def test_inside_model_edit_the_mc4_approval_still_applies(env):
    config, work = env
    asked = []
    context = ctx(config, asked)
    with model_edit_scope():
        edit_file(context, "model/main.k", "210000.", "200000.")
    assert "200000." in (work / "model" / "main.k").read_text()
    assert len(asked) == 1 and "every model change needs your approval" in asked[0].note


def test_linux_coder_and_model_agents_generic_file_edit_on_a_model_is_blocked(env):
    import asyncio
    import json

    from agents.tool_context import ToolContext
    from agents.usage import Usage

    from champion.specialists.coder import CODER_TOOLS
    from champion.specialists.linux import LINUX_TOOLS
    from champion.specialists.pydyna import MODEL

    config, work = env
    for tools in (LINUX_TOOLS, CODER_TOOLS, MODEL.tools):  # Model: its file_edit also writes only .py scripts
        tool = {t.name: t for t in tools}["file_edit"]
        context = ctx(config)
        raw = json.dumps({"path": str(work / "model" / "main.k"), "old_text": "210000.", "new_text": "1.",
                          "expected_sha256": sha(work / "model" / "main.k")})
        out = asyncio.run(tool.on_invoke_tool(ToolContext(context, usage=Usage(), tool_name="file_edit",
                                                          tool_call_id="t", tool_arguments=raw), raw))
        assert str(out).startswith("BLOCKED") and ("model_edit" in str(out) or tools is MODEL.tools), out
    assert (work / "model" / "main.k").read_text() == DECK
