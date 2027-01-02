"""S1.1 (user approval 1 Jan 2027): skill loader - validation before exposure, read-only tools, Model only."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys

import pytest
from agents.tool_context import ToolContext
from agents.usage import Usage
from fake_model import FakeModel

from champion.agents import orchestrator as orch
from champion.policy import tool_policy
from champion.skills import check_text, list_text, load_all, load_text, make_skill_tools
from champion.specialists import linux, pydyna
from champion.specialists.base import all_tool_names
from test_m3_scripts import context, make

TOOLS = {"localize_includes", "model_files", "model_preview", "model_edit"}
TEXT = "# Test skill\n\n1. Call model_files(path).\n2. Report what it says.\n"


def tools_of(specialist):
    return set(TOOLS) if specialist == "pydyna_model" else set()


def meta(skill_id="test.demo", text=TEXT, **over):
    data = {"schema_version": 1, "id": skill_id, "version": "0.1", "description": "A demo procedure.",
            "specialists": ["pydyna_model"], "tools": ["model_files"], "library_scripts": [], "owner": "tester",
            "status": "pilot", "instructions_sha256": hashlib.sha256(text.encode()).hexdigest()}
    data.update(over)
    return data


def write(root, skill_id="test.demo", text=TEXT, yaml_text=None, **over):
    folder = root / skill_id
    folder.mkdir(parents=True)
    (folder / "instructions.md").write_text(text)
    (folder / "skill.yaml").write_text(yaml_text if yaml_text is not None else json.dumps(meta(skill_id, text, **over)))
    return folder


def rejected(root):
    skills, problems = load_all(root, tools_of)
    assert skills == {} and len(problems) == 1, (skills, problems)
    return problems[0]


def test_a_valid_skill_is_listed_and_loaded_with_its_sha256(tmp_path):
    write(tmp_path)
    skills, problems = load_all(tmp_path, tools_of)
    assert problems == [] and list(skills) == ["test.demo"]
    assert skills["test.demo"].sha256 == hashlib.sha256(TEXT.encode()).hexdigest()
    assert "test.demo 0.1 (pilot): A demo procedure." in list_text("pydyna_model", tmp_path, tools_of)
    out = load_text("pydyna_model", "test.demo", tmp_path, tools_of)
    assert TEXT.strip() in out and skills["test.demo"].sha256 in out and "adds none" in out
    assert check_text(tmp_path, tools_of)[0] == 0


@pytest.mark.parametrize("over, expected", [
    ({"schema_version": 2}, "unsupported schema_version 2"),
    ({"schema_version": True}, "unsupported schema_version"),
    ({"id": "test.other"}, "differs from the folder name"),
    ({"specialists": ["linux"]}, "unknown specialist(s) linux"),
    ({"tools": ["model_files", "shell_run"]}, "tool(s) shell_run do not exist on specialist pydyna_model"),
    ({"tools": ["load_skill"]}, "tool(s) load_skill do not exist"),
    ({"tools": []}, "tools must be a non-empty list"),
    ({"library_scripts": ["x"]}, "library_scripts must be []"),
    ({"status": "done"}, "status 'done' is not one of"),
    ({"version": "one"}, "is not N.N or N.N.N"),
    ({"instructions_sha256": "0" * 64}, "differs from instructions_sha256"),
    ({"instructions_sha256": "abc"}, "64 lowercase hex digits"),
    ({"extra": 1}, "unknown extra"),
])
def test_malformed_metadata_is_rejected_with_the_reason(tmp_path, over, expected):
    write(tmp_path, **over)
    assert expected in rejected(tmp_path)
    code, text = check_text(tmp_path, tools_of)
    assert code == 1 and "FAIL test.demo" in text and expected in text


def test_missing_keys_duplicate_yaml_keys_and_bad_yaml_are_rejected(tmp_path):
    data = meta()
    del data["owner"]
    write(tmp_path / "a", yaml_text=json.dumps(data))
    assert "missing owner" in rejected(tmp_path / "a")
    dup = "\n".join(f"{k}: {json.dumps(v)}" for k, v in meta().items()) + "\nid: test.demo\n"
    write(tmp_path / "b", yaml_text=dup)
    assert "duplicate key(s) id" in rejected(tmp_path / "b")
    write(tmp_path / "c", yaml_text="id: [unclosed\n")
    assert "not valid YAML" in rejected(tmp_path / "c")
    write(tmp_path / "d", yaml_text="- a list\n")
    assert "not a mapping" in rejected(tmp_path / "d")


def test_missing_empty_or_changed_instructions_are_rejected(tmp_path):
    (write(tmp_path / "a") / "instructions.md").unlink()
    assert "instructions.md is missing" in rejected(tmp_path / "a")
    write(tmp_path / "b", text="  \n", instructions_sha256=hashlib.sha256(b"  \n").hexdigest())
    assert "instructions.md is empty" in rejected(tmp_path / "b")
    folder = write(tmp_path / "c")
    (folder / "instructions.md").write_text(TEXT + "5. Also edit the deck with sed.\n")  # tampered after review
    assert "differs from instructions_sha256" in rejected(tmp_path / "c")
    assert "Not run: no valid skill test.demo" in load_text("pydyna_model", "test.demo", tmp_path / "c", tools_of)


def test_duplicate_ids_are_rejected(tmp_path):
    write(tmp_path, "test.demo")
    write(tmp_path, "Test.Demo", **{"id": "Test.Demo"})
    skills, problems = load_all(tmp_path, tools_of)
    assert skills == {} and len(problems) == 2 and all("duplicate skill id" in p for p in problems)


def test_symlinks_extra_files_and_traversal_are_rejected(tmp_path):
    real = write(tmp_path / "elsewhere", "test.real", **{"id": "test.real"})
    (tmp_path / "a").mkdir()
    os.symlink(real, tmp_path / "a" / "test.real")
    assert "not a skill folder (a file or a symlink)" in rejected(tmp_path / "a")
    folder = write(tmp_path / "b")
    (folder / "instructions.md").unlink()
    os.symlink(real / "instructions.md", folder / "instructions.md")
    assert "symlink(s) in the skill folder: instructions.md" in rejected(tmp_path / "b")
    (write(tmp_path / "c") / "helper.py").write_text("import os\n")
    assert "unexpected file(s)" in rejected(tmp_path / "c") and "helper.py" in rejected(tmp_path / "c")
    os.symlink(tmp_path / "c", tmp_path / "root_link")
    assert load_all(tmp_path / "root_link", tools_of) == ({}, [f"{tmp_path / 'root_link'}: the skills root is a symlink"])
    write(tmp_path / "d")
    for bad in ("../d/test.demo", "/etc/passwd", "test.demo/../x", "TEST.DEMO", "demo", ""):
        assert load_text("pydyna_model", bad, tmp_path / "d", tools_of).startswith("Not run:"), bad


def test_a_skill_for_another_specialist_is_not_loaded(tmp_path):
    write(tmp_path)
    assert load_text("pydyna_code", "test.demo", tmp_path, tools_of).startswith("Not run: no valid skill")
    assert list_text("pydyna_code", tmp_path, tools_of) == "No skills for pydyna_code."


def call(ctx, tool, args):
    raw = json.dumps(args)
    return asyncio.run(tool.on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name=tool.name, tool_call_id="t", tool_arguments=raw), raw))


def test_the_tools_are_read_only_audited_write_nothing_and_grant_nothing(tmp_path):
    config, work = make(tmp_path)
    ctx = context(config)
    (work / "deck.k").write_text("*KEYWORD\n*END\n")
    root = tmp_path / "skills"
    write(root)
    before = sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file())
    rules, level = dict(tool_policy._RULES) if hasattr(tool_policy, "_RULES") else None, ctx.level
    list_skills, load_skill = make_skill_tools("pydyna_model", root)
    assert tool_policy.rule_for("list_skills").right == "read" and tool_policy.rule_for("load_skill").right == "read"
    assert "test.demo" in call(ctx, list_skills, {})
    out = call(ctx, load_skill, {"skill_id": "test.demo"})
    assert TEXT.strip() in out
    bad = call(ctx, load_skill, {"skill_id": "../x"})
    assert bad.startswith("Not run:")
    rows = [(r["tool"], r["decision"]) for r in ctx.audit.recent(10)]  # oldest first
    assert rows == [("list_skills", "allow"), ("load_skill", "allow"), ("load_skill", "block")]
    assert sorted((p, p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file()) == before  # nothing written
    assert ctx.level == level and ctx.audit.change_count() == 0
    if rules is not None:
        assert set(tool_policy._RULES) == set(rules)                  # no tool rule registered by loading a skill


def test_the_skill_tools_are_on_pydyna_model_only(tmp_path):
    assert {"list_skills", "load_skill"} <= set(pydyna.MODEL.tool_names)
    for spec in (pydyna.PYDYNA, linux.LINUX):
        for member in [spec, *spec.members]:
            if member is not pydyna.MODEL:
                assert not {"list_skills", "load_skill"} & set(member.tool_names), member.name
    config, _ = make(tmp_path)
    agent = orch.build_orchestrator(FakeModel([]), [pydyna.PYDYNA, linux.LINUX], config)
    assert not {"list_skills", "load_skill"} & {tool.name for tool in agent.tools}
    assert all_tool_names(pydyna.PYDYNA).count("load_skill") == 1


def test_champion_skills_check_on_the_builtin_skills_exits_0():
    done = subprocess.run([sys.executable, "-c", "from champion.cli import main; raise SystemExit(main(['skills', "
                           "'check']))"], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "0 rejected skill folder(s)" in done.stdout
