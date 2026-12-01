"""CR-6 (orchestrator sends the user's request, follow-ups go to the agent that changed the file) and
CR-10 (no new .py file shadows a Python module, for every agent).

Live run 28 Nov 2026 (Linux, track/pydyna dfb47ce): "Save the same script as pandas.py" went to the
Coder with a task the orchestrator wrote itself (plus "run the test suite"); the Coder created
pandas.py with the core file_create.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.context import ChampionContext
from champion.policy.scope import PolicyDenied
from champion.storage.audit import AuditLog
from champion.tools import edit
from champion.tools.changes import changed_files, undo
from champion.tools.session_info import describe_session


@pytest.fixture
def setup(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    folder = tmp_path / "cfg"
    folder.mkdir()
    (folder / "config.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n")
    return folder / "config.yaml", tmp_path, work


def make_context(setup, extra: str = "") -> ChampionContext:
    path, tmp, _ = setup
    if extra:
        path.write_text(path.read_text() + extra)
    config = load_config(path, env={}, cwd=tmp)
    return ChampionContext.from_config(config, level="1.2", audit=AuditLog())


# ------------------------------------------------------------------ CR-10

@pytest.mark.parametrize("name", ["pandas.py", "json.py", "sub/json.py", "champion.py", "sitecustomize.py"])
def test_new_py_file_that_shadows_a_module_is_blocked(setup, monkeypatch, name):
    monkeypatch.setattr(edit, "installed_modules", lambda: frozenset({"pandas"}))
    context, work = make_context(setup), setup[2]
    with pytest.raises(PolicyDenied, match=r"would shadow the (Python standard library|installed Python) module"):
        edit.create_file(context, name, "x = 1\n", create_parents=True, agent="Coder")
    with pytest.raises(PolicyDenied):  # a dry run is refused too
        edit.create_file(context, name, "x = 1\n", create_parents=True, dry_run=True, agent="Coder")
    assert not [p for p in work.rglob("*") if p.is_file()]
    assert context.audit.session_changes() == []


@pytest.mark.parametrize("name", ["shell_part.py", "pandas.txt", "pandas_script.py", "__init__.py",
                                  "conftest.py", "setup.py", "tests.py"])
def test_other_names_are_created(setup, monkeypatch, name):
    monkeypatch.setattr(edit, "installed_modules", lambda: frozenset({"pandas"}))
    context = make_context(setup)
    edit.create_file(context, name, "x = 1\n", agent="Coder")
    assert (setup[2] / name).read_text() == "x = 1\n"


def test_the_user_can_allow_a_name(setup):
    context = make_context(setup, "files:\n  allow_module_names: [json]\n")
    edit.create_file(context, "json.py", "x = 1\n", agent="Coder")
    assert (setup[2] / "json.py").exists()
    with pytest.raises(PolicyDenied):  # only the listed name
        edit.create_file(context, "csv.py", "x = 1\n", agent="Coder")


def test_allow_module_names_is_validated(setup):
    path, tmp, _ = setup
    path.write_text(path.read_text() + "files:\n  allow_module_names: json\n")
    with pytest.raises(Exception, match="files.allow_module_names must be a list of module names"):
        load_config(path, env={}, cwd=tmp)


def test_move_to_a_shadowing_name_is_blocked_and_an_existing_file_can_still_be_edited(setup):
    context, work = make_context(setup), setup[2]
    (work / "a.py").write_text("x = 1\n")
    with pytest.raises(Exception, match="destination .*json.py: BLOCKED - json.py would shadow"):
        edit.organize_files(context, [{"source": "a.py", "destination": "json.py"}], agent="Coder")
    assert (work / "a.py").exists() and not (work / "json.py").exists()
    (work / "csv.py").write_text("x = 1\n")  # already there (the user's): editing it is not creating it
    edit.edit_file(context, "csv.py", "x = 1", "x = 2", agent="Coder")
    assert (work / "csv.py").read_text() == "x = 2\n"


def test_file_create_tool_answers_blocked_with_the_reason(setup):
    from agents.tool_context import ToolContext

    context = make_context(setup)
    args = json.dumps({"path": "json.py", "content": "x = 1\n"})
    tc = ToolContext(context=context, tool_name="file_create", tool_call_id="t1", tool_arguments=args)
    out = asyncio.run(edit.file_create.on_invoke_tool(tc, args))
    assert out.startswith("BLOCKED: json.py would shadow the Python standard library module json"), out
    assert "Ask the user for another name" in out and "files.allow_module_names" in out


# ------------------------------------------------------------------ CR-6

def test_orchestrator_rules_send_the_request_as_asked():
    from champion.specialists.base import SpecialistSpec

    spec = SpecialistSpec(name="linux", title="Linux", description="Linux work.", instructions="Do it.")
    text = orch.orchestrator_instructions([spec])
    assert "Send the request as the user asked it" in text
    assert "Never write\n  code, a script or file content for a specialist" in text
    assert '"run the tests"' in text and "never add requirements or steps" in text
    assert "goes to the specialist that changed it" in text
    assert "never write code or file content for a sub-agent" in orch.GROUP_RULES


def render(instructions, context, owners, name=orch.ORCHESTRATOR_NAME):
    return orch.with_current_level(instructions, owners)(SimpleNamespace(context=context), SimpleNamespace(name=name))


def test_orchestrator_sees_who_changed_which_file_also_after_undo(setup):
    context = make_context(setup)
    assert "Files changed in this session" not in render("I", context, {"PyDyna": "pydyna_agent"})
    edit.create_file(context, "shell_part.py", "x = 1\n", agent="PyDyna/Code")
    edit.create_file(context, "notes.txt", "n\n", agent="Coder")
    owners = {"PyDyna": "pydyna_agent", "Coder": "coder_agent"}
    text = render("I", context, owners)
    assert "Files changed in this session (oldest first):\n" \
           "- shell_part.py: created by PyDyna/Code -> pydyna_agent\n" \
           "- notes.txt: created by Coder -> coder_agent" in text
    undo(context)  # removes notes.txt (the last change)
    text = render("I", context, owners)
    assert "- notes.txt: created by Coder -> coder_agent (undone)" in text
    assert text.count("\n- ") == 2  # the undo row itself is not listed
    assert "Files changed" not in orch.with_current_level("I")(SimpleNamespace(context=context),
                                                              SimpleNamespace(name="Linux"))  # specialists: no list


def test_build_orchestrator_passes_the_specialists_as_owners(setup):
    from champion.specialists.base import SpecialistSpec

    context = make_context(setup)
    spec = SpecialistSpec(name="linux", title="Linux", description="Linux work.", instructions="Do it.")
    agent = orch.build_orchestrator("m", [spec], context.config)
    edit.create_file(context, "run.sh", "echo\n", agent="Linux")
    assert "- run.sh: created by Linux -> linux_agent" in agent.instructions(SimpleNamespace(context=context), agent)


def test_session_info_lists_the_changed_files(setup):
    context = make_context(setup)
    edit.create_file(context, "shell_part.py", "x = 1\n", agent="PyDyna/Code")
    rows = describe_session(context)["files_changed"]
    assert rows == changed_files(context)
    assert [(r["action"], r["agent"], r["undone"]) for r in rows] == [("created", "PyDyna/Code", False)]
    assert rows[0]["path"].endswith("shell_part.py")
