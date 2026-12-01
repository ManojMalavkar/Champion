"""CR-8 agents.<name>.model_id: a model per specialist or sub-agent.

The user's atlas server offers atlas/gpt-oss-120b, atlas/qwen3.8-27b and atlas/glm-5.3-flash; the user
wants one model for the chat and another for coding. The orchestrator and memory summaries keep
llm.model_id; a sub-agent uses its own model_id, else its group's, else llm.model_id.
"""

import asyncio
import sys
import types

import pytest
from agents import Agent
from fake_model import FakeModel, text

import champion.core.runtime as runtime_module
from champion import doctor
from champion.agents.orchestrator import build_specialist_agent
from champion.chat import chat_loop
from champion.core.config import ConfigError, agent_model_id, load_config
from champion.core.runtime import ChampionRuntime, RuntimeSetupError
from champion.specialists.base import SpecialistSpec
from champion.storage.audit import AuditLog
from champion.tools.session_info import describe_session

ATLAS = "https://genai.atlas.intra.chrysler.com/v1"
ENV = {"LLM_KEY": "none"}
CHAT, CODE = "atlas/gpt-oss-120b", "atlas/glm-5.3-flash"


def make_config(tmp_path, agents="", llm="  api: chat\n"):
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    (folder / "config.yaml").write_text(f"llm:\n  model_id: {CHAT}\n  api_key_env: LLM_KEY\n  base_url: {ATLAS}\n"
                                        + llm + ("agents:\n" + agents if agents else ""))
    return load_config(folder / "config.yaml", env=ENV, cwd=tmp_path)


def runtime_for(config, monkeypatch, built=None):
    """A runtime with Champion's own client (no request is sent); records the models it builds."""
    built = [] if built is None else built
    real = runtime_module.build_model
    monkeypatch.setattr(runtime_module, "build_model",
                        lambda cfg, client, model_id=None: built.append(model_id or cfg.get("llm.model_id"))
                        or real(cfg, client, model_id))
    return ChampionRuntime(config, env=ENV, audit=AuditLog())


# ------------------------------------------------------------------ config

def test_own_model_then_the_groups_then_llm_model_id(tmp_path):
    config = make_config(tmp_path, "  grp:\n    model_id: atlas/qwen3.8-27b\n"
                                   f"  grp_code:\n    model_id: '{CODE} '\n")
    assert agent_model_id(config, "grp_code", "grp") == CODE  # own (spaces removed)
    assert agent_model_id(config, "grp_keyword", "grp") == "atlas/qwen3.8-27b"  # the group's
    assert agent_model_id(config, "grp") == "atlas/qwen3.8-27b"
    assert agent_model_id(config, "linux_coder") == CHAT  # llm.model_id
    assert not any("model_id" in warning for warning in config.warnings)


@pytest.mark.parametrize("value", ["''", "'  '", "5", "[a]"])
def test_an_empty_or_non_text_model_id_is_refused(tmp_path, value):
    with pytest.raises(ConfigError, match="agents.linux_coder.model_id must be a model name"):
        make_config(tmp_path, f"  linux_coder:\n    model_id: {value}\n")


# ------------------------------------------------------------------ orchestrator

def test_a_group_and_its_sub_agent_get_the_model_the_resolver_gives():
    member = SpecialistSpec(name="cr8_member", title="Member", description="m", instructions="m")
    group = SpecialistSpec(name="cr8_group", title="Group", description="g", instructions="g", members=(member,))
    default, own = FakeModel([text("d")]), FakeModel([text("o")])
    calls = []

    def models(spec, parent):
        calls.append((spec.name, parent.name if parent else None))
        return own
    agent = build_specialist_agent(group, default, None, models=models)
    assert agent.model is own
    assert sorted(calls) == [("cr8_group", None), ("cr8_member", "cr8_group")]
    assert build_specialist_agent(group, default, None).model is default  # no resolver: one model, as before


# ------------------------------------------------------------------ runtime

def test_runtime_builds_each_model_once_and_keeps_the_orchestrator_on_llm_model_id(tmp_path, monkeypatch):
    built = []
    config = make_config(tmp_path, f"  linux_coder:\n    model_id: {CODE}\n  coder:\n    model_id: {CODE}\n")
    runtime = runtime_for(config, monkeypatch, built)
    assert runtime.agent_models == {"linux_coder_agent": CODE, "coder_agent": CODE}
    assert built == [CHAT, CODE]  # the orchestrator's model, then glm once for both agents
    assert runtime.agent.model is runtime.model and runtime.model.model == CHAT


def test_without_agent_models_nothing_changes(tmp_path, monkeypatch):
    built = []
    runtime = runtime_for(make_config(tmp_path), monkeypatch, built)
    assert runtime.agent_models == {} and built == [CHAT]


def test_an_unknown_agent_name_stops_champion(tmp_path, monkeypatch):
    config = make_config(tmp_path, f"  linux_coderr:\n    model_id: {CODE}\n")
    with pytest.raises(RuntimeSetupError, match="agents.linux_coderr.model_id: there is no agent 'linux_coderr'"):
        runtime_for(config, monkeypatch)
    with pytest.raises(RuntimeSetupError, match="linux_coderr"):  # also with a given model (tests)
        ChampionRuntime(config, model=FakeModel([text("ok")]), audit=AuditLog())


def test_chat_start_line_and_session_info_show_the_agent_models(tmp_path, monkeypatch):
    config = make_config(tmp_path, f"  linux_coder:\n    model_id: {CODE}\n")
    runtime = runtime_for(config, monkeypatch)
    out = []

    def read_line(prompt):
        raise EOFError
    asyncio.run(chat_loop(runtime, read_line, out.append))
    assert f"Agent models: linux_coder_agent {CODE}; all other agents: {CHAT}." in out
    assert describe_session(runtime.context)["agent_models"] == {"linux_coder": CODE}


def test_no_agent_models_line_without_agent_models(tmp_path):
    runtime = ChampionRuntime(make_config(tmp_path), model=FakeModel([text("ok")]), audit=AuditLog(),
                              agent_factory=lambda m: Agent(name="Champion", model=m))
    out = []

    def read_line(prompt):
        raise EOFError
    asyncio.run(chat_loop(runtime, read_line, out.append))
    assert not any(line.startswith("Agent models") for line in out)


# ------------------------------------------------------------------ doctor

def test_doctor_lists_and_checks_every_agent_model(tmp_path):
    config = make_config(tmp_path, f"  linux_coder:\n    model_id: {CODE}\n", llm="  api: chat\n  model_ids: [atlas/qwen3.8-27b]\n")
    [line] = [r for r in doctor.check_config(config) if r.name == "Agent models"]
    assert line.detail == f"linux_coder {CODE}; all other agents: {CHAT}"
    assert doctor.models_to_check(config) == [CHAT, "atlas/qwen3.8-27b", CODE]


def fake_openai(monkeypatch, chat_calls=None, responses_output=None):
    class Completions:
        def create(self, **kwargs):
            assert kwargs["tools"][0]["function"]["name"] == "ping"
            calls = chat_calls.get(kwargs["model"], [])
            message = types.SimpleNamespace(tool_calls=calls or None)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

    class Responses:
        def create(self, **kwargs):
            assert kwargs["tools"][0]["name"] == "ping"
            return types.SimpleNamespace(output=[types.SimpleNamespace(type=t) for t in responses_output])

    class Client:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())
            self.responses = Responses()

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=Client))


def test_doctor_tool_call_check_with_chat_completions(tmp_path, monkeypatch):
    fake_openai(monkeypatch, chat_calls={CHAT: [object()]})  # glm answers without a tool call
    config = make_config(tmp_path, f"  linux_coder:\n    model_id: {CODE}\n")
    results = doctor.check_tool_calls(config, env=ENV)
    assert [(r.name, r.status) for r in results] == [(f"Model {CHAT} tools", doctor.OK),
                                                     (f"Model {CODE} tools", doctor.WARN)]
    assert results[0].detail == "tool call returned (Chat Completions API)"
    assert results[1].detail == "answered without calling the tool"


def test_doctor_tool_call_check_names_the_mcp_call_problem(tmp_path, monkeypatch):
    """The atlas Responses API answer seen on Linux (CR-7): the tool call as an mcp_call item."""
    fake_openai(monkeypatch, responses_output=["reasoning", "mcp_call"])
    [result] = doctor.check_tool_calls(make_config(tmp_path, llm="  api: responses\n"), env=ENV)
    assert result.status == doctor.WARN and "set llm.api: chat" in result.detail
    fake_openai(monkeypatch, responses_output=["reasoning", "function_call"])
    [result] = doctor.check_tool_calls(make_config(tmp_path, llm="  api: responses\n"), env=ENV)
    assert result.status == doctor.OK and "Responses API" in result.detail


def test_doctor_online_runs_the_tool_call_check(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(doctor, "check_online", lambda config, env=None: seen.append("online") or [])
    monkeypatch.setattr(doctor, "check_tool_calls", lambda config, env=None: seen.append("tools") or [])
    doctor.run_checks(make_config(tmp_path), online=True, env=ENV)
    assert seen == ["online", "tools"]
    seen.clear()
    doctor.run_checks(make_config(tmp_path), env=ENV)
    assert seen == []
