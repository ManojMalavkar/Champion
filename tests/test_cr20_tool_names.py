"""CR-20: a tool name with junk after it (gpt-oss, Linux 5 Dec 2026: "find_dpf_operatorsริม") is repaired."""

import asyncio

import pytest
from agents import Agent, Runner, function_tool
from fake_model import FakeModel, text, tool_call

from champion.core.config import load_config
from champion.core.runtime import build_model
from champion.core.tool_names import ToolNameRepair, repaired_name

KNOWN = {"find_dpf_operators", "lookup_dpf_api", "run"}


@pytest.mark.parametrize("name, fixed", [
    ("find_dpf_operatorsริม", "find_dpf_operators"),
    ("find_dpf_operators<|channel|>commentary", "find_dpf_operators"),
    ("lookup_dpf_api ", "lookup_dpf_api"),
    ("lookup_dpf_api.json", "lookup_dpf_api"),
    ("find_dpf_operators", None),          # already right
    ("find_dpf_operators2", None),         # another name, not junk
    ("runner", None),                      # a different word that starts with a tool name
    ("ริมfind_dpf_operators", None),       # junk first: no guess
    ("delete_everythingริม", None),        # unknown tool
])
def test_only_junk_after_a_known_name_is_repaired(name, fixed):
    assert repaired_name(name, KNOWN) == fixed


CALLS = []


@function_tool
def find_dpf_operators(query: str) -> str:
    """Find DPF operators (test)."""
    CALLS.append(query)
    return "global_kinetic_energy"


def test_the_agent_runs_the_tool_instead_of_failing():
    inner = FakeModel([tool_call("find_dpf_operatorsริม", {"query": "kinetic"}), text("done")])
    model = ToolNameRepair(inner)
    agent = Agent(name="t", instructions="x", model=model, tools=[find_dpf_operators])
    result = asyncio.run(Runner.run(agent, "go"))
    assert result.final_output == "done" and CALLS == ["kinetic"]
    assert model.repairs == [("find_dpf_operatorsริม", "find_dpf_operators")]


def test_an_unknown_tool_still_fails_as_before():
    from agents.exceptions import ModelBehaviorError
    model = ToolNameRepair(FakeModel([tool_call("delete_everythingริม", {})]))
    agent = Agent(name="t", instructions="x", model=model, tools=[find_dpf_operators])
    with pytest.raises(ModelBehaviorError, match="not found"):
        asyncio.run(Runner.run(agent, "go"))


def test_every_built_model_repairs(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "config.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n")
    config = load_config(tmp_path / "config.yaml", env={}, cwd=tmp_path)
    from openai import AsyncOpenAI
    model = build_model(config, AsyncOpenAI(api_key="x", base_url="http://localhost:1"))
    assert isinstance(model, ToolNameRepair) and model.model == "m"
