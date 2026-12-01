"""CR-14: no-tool label and forced first tool call.

Linux runs 29 Nov 2026 (a94dbd3): "Show the fields of *MAT_024 with their units and source." was
answered twice from the model's memory ("1 model call(s)", no specialist): an invented table with
SI units and "LS-Dyna Keyword Manual" as source. CR-13 never ran because no specialist was called.
"""

import asyncio

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.specialists.base import SpecialistSpec
from champion.specialists.registry import check_spec
from champion.storage.audit import AuditLog

USER = "Show the fields of *MAT_024 with their units and source."
KEYWORD = r"\*[A-Z][A-Z0-9_]{2,}"
ROUTED = SpecialistSpec(name="cr14_dyna", title="Dyna", description="Dyna.", instructions="Answer.",
                        route_patterns=(KEYWORD, r"(?i)\bpydyna\b"))
OTHER = SpecialistSpec(name="cr14_other", title="Other", description="Other.", instructions="Answer.",
                       route_patterns=(r"(?i)\bunits\b",))
PLAIN = SpecialistSpec(name="cr14_plain", title="Plain", description="Plain.", instructions="Answer.")


def make_config(tmp_path, extra=""):
    # CR-16: these tests are the tool_choice mode (route_mode: direct is tested in test_cr16_direct_route.py)
    extra = (extra.replace("orchestration:\n", "orchestration:\n  route_mode: tool_choice\n", 1)
             if "orchestration:\n" in extra else extra + "orchestration:\n  route_mode: tool_choice\n")
    (tmp_path / "work").mkdir(exist_ok=True)
    (tmp_path / "cfg").mkdir(exist_ok=True)
    (tmp_path / "cfg" / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n{extra}")
    return load_config(tmp_path / "cfg" / "config.yaml", env={}, cwd=tmp_path)


@pytest.fixture
def config(tmp_path):
    return make_config(tmp_path)


def ask(config, top, specs, models=None, message=USER):
    models = models or {}
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, specs, config, models=lambda spec, parent: models.get(spec.name) or FakeModel([text("answer")])))
    turn = asyncio.run(rt.ask(message))
    return rt, turn.text


def test_a_turn_without_any_tool_call_says_so(config):
    _, reply = ask(config, FakeModel([text("an invented table")]), [PLAIN], message="hello")
    assert reply == f"an invented table\n\n{orch.NO_TOOL_NOTE}"
    assert "no specialist or tool was used" in orch.NO_TOOL_NOTE


def test_a_turn_with_a_tool_call_has_no_label(config):
    top = FakeModel([tool_call("cr14_plain_agent", {"input": "x"}), text("Champion's reply")])
    _, reply = ask(config, top, [PLAIN], message="hello")
    assert orch.NO_TOOL_NOTE not in reply


def test_a_matching_message_forces_that_specialist_on_the_first_call_only(config):
    top = FakeModel([tool_call("cr14_dyna_agent", {"input": USER}), text("Champion's reply")])
    rt, _ = ask(config, top, [ROUTED, PLAIN])
    assert rt.route == "cr14_dyna_agent"
    assert [c["tool_choice"] for c in top.calls] == ["cr14_dyna_agent", None]  # reset after the tool call
    assert rt.agent.model_settings.tool_choice is None  # the session's agent itself is unchanged


def test_no_match_leaves_the_choice_to_the_model(config):
    top = FakeModel([text("hi")])
    rt, _ = ask(config, top, [ROUTED, PLAIN], message="hello, which folder am I in?")
    assert rt.route is None and top.calls[0]["tool_choice"] is None


def test_two_matching_specialists_require_a_tool_call(config):
    top = FakeModel([tool_call("cr14_dyna_agent", {"input": USER}), text("reply")])
    rt, _ = ask(config, top, [ROUTED, OTHER])
    assert rt.route == orch.REQUIRED and top.calls[0]["tool_choice"] == "required"


def test_the_config_switch_turns_routing_off(tmp_path):
    config = make_config(tmp_path, "orchestration:\n  route_first_call: false\n")
    top = FakeModel([text("from memory")])
    rt, reply = ask(config, top, [ROUTED])
    assert rt.route is None and top.calls[0]["tool_choice"] is None
    assert reply.endswith(orch.NO_TOOL_NOTE)  # the label still says it


def test_only_specialists_offered_at_this_level_are_forced():
    routes = (("a_agent", (KEYWORD,)), ("b_agent", (KEYWORD,)))
    assert orch.route_choice(USER, routes, {"a_agent"}) == "a_agent"
    assert orch.route_choice(USER, routes, set()) is None
    assert orch.route_choice(USER, routes, {"a_agent", "b_agent"}) == orch.REQUIRED
    assert orch.route_choice("", routes, {"a_agent"}) is None


def test_the_keyword_pattern_on_the_linux_messages():
    routes = (("dyna", ROUTED.route_patterns),)
    for message in (USER, "Write a PyDyna script shell_part.py ... steel *MAT_024, 1.5 mm shells.",
                    "add *CONTROL_TERMINATION", "pydyna"):
        assert orch.route_choice(message, routes, {"dyna"}) == "dyna", message
    for message in ("hello", "show **bold** text", "*a lower-case star", "list the folder"):
        assert orch.route_choice(message, routes, {"dyna"}) is None, message


def test_check_spec_refuses_bad_route_patterns():
    bad = SpecialistSpec(name="cr14_bad", title="B", description="B.", instructions="B.", route_patterns=("([",))
    assert any("not a valid regular expression" in p for p in check_spec(bad))
    listed = SpecialistSpec(name="cr14_list", title="B", description="B.", instructions="B.", route_patterns=[KEYWORD])
    assert "route_patterns must be a tuple of non-empty strings" in check_spec(listed)
    member = SpecialistSpec(name="cr14_member", title="M", description="M.", instructions="M.", route_patterns=(KEYWORD,))
    group = SpecialistSpec(name="cr14_group", title="G", description="G.", instructions="G.", members=(member,))
    assert check_spec(group) == []  # CR-16.1: a member of a group may declare them (member route)
    assert check_spec(ROUTED) == []
