"""CR-16: Champion calls the one matching specialist itself, with the user's words as the task.

Linux runs 29 Nov 2026: the orchestrator rewrote the task every time ("MAT_ADD_EROSION",
"PIECEWISE LINEAR PLASTICITY WITH KINEMATIC HARDENING", "two nodes and one quad element") and
atlas/gpt-oss-120b ignores tool_choice (CR-14), so the route could not be forced on every server.
"""

import asyncio

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.chat import answer
from champion.core.config import ConfigError, load_config
from champion.core.runtime import ChampionRuntime
from champion.specialists.base import SpecialistSpec
from champion.storage.audit import AuditLog

USER = "Write a script shell_part.py with one shell part, steel *MAT_024, 1.5 mm."
KEYWORD = r"\*[A-Z][A-Z0-9_]{2,}"
SOLO = SpecialistSpec(name="cr16_solo", title="Solo", description="Solo.", instructions="Answer.",
                      route_patterns=(KEYWORD,))
MEMBER = SpecialistSpec(name="cr16_member", title="Member", description="M.", instructions="Answer.")
GROUP = SpecialistSpec(name="cr16_group", title="Group", description="G.", instructions="Route.",
                       members=(MEMBER,), route_patterns=(r"(?i)\bgroupword\b",))
OTHER = SpecialistSpec(name="cr16_other", title="Other", description="O.", instructions="Answer.",
                       route_patterns=(r"(?i)\bsteel\b",))
PLAIN = SpecialistSpec(name="cr16_plain", title="Plain", description="P.", instructions="Answer.")


def make_config(tmp_path, extra=""):
    (tmp_path / "work").mkdir(exist_ok=True)
    (tmp_path / "c.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n{extra}")
    return load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path)


def runtime(config, top, specs, models):
    return ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, specs, config, models=lambda spec, parent: models.get(spec.name) or FakeModel([text("other answer")])))


def test_the_matching_specialist_gets_the_users_words_and_its_answer_is_shown(tmp_path):
    top, solo = FakeModel([]), FakeModel([text("Solo's answer\n\nline two")])  # top: any call fails
    rt = runtime(make_config(tmp_path), top, [SOLO, PLAIN], {"cr16_solo": solo})
    events = []
    turn = asyncio.run(rt.ask(USER, on_tool_event=events.append))
    header = orch.ROUTE_HEADER.format(agent="Solo")
    assert turn.text == f"{header}\n\nSolo's answer\n\nline two" and not turn.verbatim
    assert top.calls == [] and rt.route == "cr16_solo_agent"
    assert USER in str(solo.calls[0]["input"]) and str(solo.calls[0]["input"]).count(USER) == 1
    assert (events[0].phase, events[0].agent, events[0].tool) == ("start", "Champion", "cr16_solo_agent")
    assert events[-1].phase == "end" and events[-1].tool == "cr16_solo_agent"
    assert turn.usage.requests == 1  # the specialist's own model call
    assert [(r["tool"], r["agent"]) for r in rt.audit.recent(5)] == [("cr16_solo_agent", "Champion")]


def test_a_group_with_one_answer_is_shown_verbatim_as_in_cr13(tmp_path):
    group = FakeModel([tool_call("cr16_member_agent", {"input": "x"}), text("REWRITE")])
    member = FakeModel([text("a,b\n1,2")])
    rt = runtime(make_config(tmp_path), FakeModel([]), [GROUP], {"cr16_group": group, "cr16_member": member})
    turn = asyncio.run(rt.ask("groupword please"))
    assert turn.text == f"{orch.VERBATIM_HEADER.format(agent='Group/Member')}\na,b\n1,2" and turn.verbatim


def test_the_chat_shows_the_call_line_and_the_header(tmp_path):
    rt = runtime(make_config(tmp_path), FakeModel([]), [SOLO], {"cr16_solo": FakeModel([text("done")])})
    lines, shown = [], []
    assert asyncio.run(answer(rt, USER, lines.append, show_answer=shown.append))
    assert lines[0].startswith("  -> cr16_solo_agent(") and "shell_part.py" in lines[0]
    assert shown == [f"{orch.ROUTE_HEADER.format(agent='Solo')}\n\ndone"]


def test_the_routed_turn_is_in_the_conversation(tmp_path):
    top = FakeModel([text("next answer")])
    rt = runtime(make_config(tmp_path), top, [SOLO], {"cr16_solo": FakeModel([text("Solo's answer")])})
    asyncio.run(rt.ask(USER))
    asyncio.run(rt.ask("thanks, and now?"))
    seen = str(top.calls[0]["input"])
    assert USER in seen and "Solo's answer" in seen and "did not rewrite the answer" in seen


@pytest.mark.parametrize("message, extra", [
    ("hello", ""),  # no match
    (USER, "orchestration:\n  route_first_call: false\n"),
])
def test_no_match_or_routing_off_goes_to_the_model(tmp_path, message, extra):
    top = FakeModel([text("model answer")])
    rt = runtime(make_config(tmp_path, extra), top, [SOLO, PLAIN], {})
    assert asyncio.run(rt.ask(message)).text.startswith("model answer") and len(top.calls) == 1


def test_several_matches_go_to_the_model(tmp_path):
    top = FakeModel([text("model answer")])
    rt = runtime(make_config(tmp_path), top, [SOLO, OTHER], {})
    assert asyncio.run(rt.ask(USER)).text.startswith("model answer") and rt.route is None


def test_tool_choice_mode_keeps_cr14(tmp_path):
    top = FakeModel([tool_call("cr16_solo_agent", {"input": USER}), text("Champion's reply")])
    rt = runtime(make_config(tmp_path, "orchestration:\n  route_mode: tool_choice\n"), top, [SOLO], {})
    asyncio.run(rt.ask(USER))
    assert [c["tool_choice"] for c in top.calls] == ["cr16_solo_agent", None]


def test_a_failed_specialist_is_shown_as_is(tmp_path):
    class Boom(FakeModel):
        async def get_response(self, *args, **kwargs):
            raise RuntimeError("server down")
    rt = runtime(make_config(tmp_path), FakeModel([]), [SOLO], {"cr16_solo": Boom([])})
    turn = asyncio.run(rt.ask(USER))
    assert "did not rewrite" not in turn.text and turn.text.strip()


def test_route_mode_is_checked(tmp_path):
    with pytest.raises(ConfigError, match="route_mode"):
        make_config(tmp_path, "orchestration:\n  route_mode: sometimes\n")
