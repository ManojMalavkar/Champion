"""T1.5a-MC-W P1 (F7, decision 2): the main assistant, the Linux specialist and the Code specialist never read
engineering-model contents (filesystem_read, filesystem_grep, shell head/tail/grep/...): model inspection goes
through pydyna_agent's controlled tools. Solver logs (.message, d3hsp, error logs, HPC files) stay readable and
searchable with bounded output; listing and metadata stay available."""

import asyncio
import json

import pytest
from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.core.config import load_config
from champion.core.context import ChampionContext
from champion.storage.audit import AuditLog

DECK = "*KEYWORD\n*INCLUDE\nparts.txt\n*PART\nshaft\n70000072,1,99999999\n*END\n"


@pytest.fixture
def env(tmp_path):
    work = (tmp_path / "work").resolve()
    (work / "model").mkdir(parents=True)
    (work / "model" / "main.k").write_text(DECK)
    (work / "model" / "parts.txt").write_text("*KEYWORD\n*PART\nbody\n1,1,1\n*END\n")
    (work / "run").mkdir()
    (work / "run" / "messag").write_text(" *** Error 70021 (KEY+21)\n   part 70000072 undefined material\n")
    (work / "run" / "d3hsp").write_text(" normal termination\n")
    (work / "run" / "job.message").write_text("Error: part 70000072\n")
    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "config.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n")
    config = load_config(folder / "config.yaml", env={}, cwd=tmp_path)
    context = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    context.approver = lambda request: True
    return context, work


def tools_of(owner):
    if owner == "main":
        from champion.agents.orchestrator import MAIN_FILE_TOOLS
        return {t.name: t for t in MAIN_FILE_TOOLS}
    if owner == "linux":
        from champion.specialists.linux import LINUX_TOOLS
        return {t.name: t for t in LINUX_TOOLS}
    from champion.specialists.coder import CODER_TOOLS
    return {t.name: t for t in CODER_TOOLS}


def call(context, tool, args):
    raw = json.dumps(args)
    return str(asyncio.run(tool.on_invoke_tool(
        ToolContext(context, usage=Usage(), tool_name=tool.name, tool_call_id="t", tool_arguments=raw), raw)))


@pytest.mark.parametrize("owner", ["main", "linux", "coder"])
def test_reading_a_model_file_is_refused(env, owner):
    context, work = env
    out = call(context, tools_of(owner)["filesystem_read"], {"path": "model/main.k"})
    assert out.startswith("BLOCKED") and "pydyna_agent" in out and "70000072" not in out, out


@pytest.mark.parametrize("owner", ["linux", "coder"])
def test_grep_never_shows_model_lines(env, owner):
    context, work = env
    grep = tools_of(owner)["filesystem_grep"]
    out = call(context, grep, {"text": "70000072", "path": "model/main.k"})
    assert out.startswith("BLOCKED") and "70000072," not in out, out
    out = call(context, grep, {"text": "70000072", "path": "."})  # a folder: model files are skipped, logs searched
    assert "99999999" not in out and "main.k:" not in out, out
    assert "messag:2" in out and "job.message:1" in out and "engineering-model file(s) not searched" in out, out


def test_include_file_of_the_named_model_is_also_protected(env):
    context, work = env
    context.recent_model_files.append(str(work / "model" / "main.k"))
    out = call(context, tools_of("linux")["filesystem_read"], {"path": "model/parts.txt"})
    assert out.startswith("BLOCKED"), out


def test_linux_shell_reads_of_a_model_are_refused_but_metadata_and_logs_work(env):
    context, work = env
    shell = tools_of("linux")["shell_run"]
    for argv in (["head", "-n", "5", "model/main.k"], ["tail", "model/main.k"], ["grep", "PART", "model/main.k"]):
        out = call(context, shell, {"argv": argv})
        assert out.startswith("BLOCKED") and "shaft" not in out, (argv, out)
    pipe = tools_of("linux")["shell_pipeline"]
    out = call(context, pipe, {"steps": [{"argv": ["grep", "PART", "model/main.k"]}, {"argv": ["wc", "-l"]}]})
    assert out.startswith("BLOCKED"), out
    assert "main.k" in call(context, shell, {"argv": ["ls", "-l", "model"]})
    assert "main.k" in call(context, shell, {"argv": ["stat", "model/main.k"]})
    assert "Error 70021" in call(context, shell, {"argv": ["grep", "Error", "run/messag"]})
    assert "normal termination" in call(context, shell, {"argv": ["tail", "-n", "3", "run/d3hsp"]})


def test_solver_logs_stay_readable_and_bounded(env):
    context, work = env
    read = tools_of("linux")["filesystem_read"]
    assert "undefined material" in call(context, read, {"path": "run/messag"})
    assert "Error" in call(context, read, {"path": "run/job.message", "max_chars": 50})


def test_the_model_agent_keeps_its_controlled_tools():
    from champion.specialists.pydyna import MODEL

    names = {t.name for t in MODEL.tools}
    assert {"model_preview", "model_files", "run_model_script", "model_edit"} <= names
