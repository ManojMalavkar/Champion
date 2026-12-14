"""CR-24.4 (AM5 round 1, Linux 9 Dec 2026: three identical refused run_model_script calls, then another sub-agent
explored for 29 model calls and 410499 tokens): repeated refused calls are not run again and the third ends the
turn; specialist calls and tokens per message are limited; the user is told which limit stopped the turn."""

import asyncio

import pytest
from agents import RunConfig, Runner
from fake_model import FakeModel, text, tool_call
from test_cr11_specialist_failure import SPEC, RaisingModel, context  # noqa: F401 (fixture)

from champion.agents import orchestrator as orch
from champion.core.hooks import SpecialistHooks
from champion.core.limits import STOP_HEADER, TurnLimitReached, check_specialist_call
from champion.core.requests import begin_turn
from champion.policy.scope import PolicyDenied
from champion.tools.guard import run_guarded_async


class Ctx:
    def __init__(self, context, agent="PyDyna/Model"):
        self.context = context
        self.agent = type("A", (), {"name": agent})()


class Limits:
    def __init__(self, config, **values):
        self.config, self.values = config, values

    def get(self, key, default=None):
        name = key.split(".")[-1]
        return self.values[name] if name in self.values else self.config.get(key, default)

    def __getattr__(self, name):
        return getattr(self.config, name)


def call(context, action, args=None):
    return asyncio.run(run_guarded_async(Ctx(context), "run_model_script", args or {"path": "model_x.py"}, action))


def test_a_repeated_refused_call_is_not_run_again_and_the_third_ends_the_turn(context):
    begin_turn(context, "Extract all materials from /m/main.k")
    ran = []

    async def refused():
        ran.append(1)
        raise PolicyDenied("the script reviewer refused model_x.py")
    first = call(context, refused)
    second = call(context, refused)
    assert second.startswith("STOPPED: this exact run_model_script call was refused before") and not context.turn_stop
    third = call(context, refused)
    assert first.startswith("BLOCKED: the script reviewer refused") and len(ran) == 1
    assert third.startswith("STOPPED:") and context.turn_stop.startswith(f"{STOP_HEADER}: run_model_script was "
                                                                          "called 3 times with the same arguments")


def test_a_changed_file_or_a_success_is_not_a_repeat(context, tmp_path):
    begin_turn(context, "run it")
    script = context.working_directory / "model_y.py"
    script.write_text("print(1)\n")

    async def not_run():
        return "Not run: the static check found 1 error"
    assert call(context, not_run, {"path": "model_y.py"}).startswith("Not run:")
    script.write_text("print(2)  # fixed\n")
    assert call(context, not_run, {"path": "model_y.py"}).startswith("Not run:")  # changed file: runs again

    async def ok():
        return "Run: PASSED"
    assert call(context, ok, {"path": "other.py"}) == call(context, ok, {"path": "other.py"}) == "Run: PASSED"


def test_the_switch_turns_the_repeat_check_off(context):
    context.config = Limits(context.config, prevent_repeated_action=False)
    begin_turn(context, "x")
    ran = []

    async def refused():
        ran.append(1)
        raise PolicyDenied("no")
    call(context, refused), call(context, refused)
    assert len(ran) == 2


def run(context, top_outputs, inner_outputs):
    top = FakeModel(top_outputs)
    agent = orch.build_orchestrator(top, [SPEC], context.config, models=lambda spec, parent: RaisingModel(inner_outputs))
    result = asyncio.run(Runner.run(agent, "why did it crash?", context=context,
                                    run_config=RunConfig(tracing_disabled=True)))
    return result.final_output, top


def test_the_specialist_call_limit_ends_the_turn_with_the_reason(context):
    context.config = Limits(context.config, max_specialist_calls=1)
    begin_turn(context, "why did it crash?")
    answer, top = run(context, [tool_call("cr11_demo_agent", {"input": "a"}, call_id="c1"),
                                tool_call("cr11_demo_agent", {"input": "b"}, call_id="c2"), text("own analysis")],
                      [text("first answer")])
    assert answer.startswith(f"{STOP_HEADER}: the limit of 1 specialist calls per request was reached")
    assert "orchestration.max_specialist_calls" in answer and len(top.calls) == 2  # no third model call


def test_the_token_limit(context):
    context.config = Limits(context.config, max_turn_tokens=1000)
    begin_turn(context, "x")
    context.turn_tokens = 1000
    assert check_specialist_call(context, "PyDyna").startswith(f"{STOP_HEADER}: the limit of 1000 model tokens")
    with pytest.raises(TurnLimitReached):
        asyncio.run(SpecialistHooks().on_llm_start(Ctx(context), None, "", []))
    failure = orch.specialist_failure(SPEC, 20)(None, TurnLimitReached(context.turn_stop))
    assert failure.startswith("STOPPED: Champion stopped this turn")


def test_tokens_are_counted_and_the_counts_start_again_each_turn(context):
    begin_turn(context, "x")
    usage = type("U", (), {"total_tokens": 1234})()
    asyncio.run(SpecialistHooks().on_llm_end(Ctx(context), None, type("R", (), {"usage": usage})()))
    assert context.turn_tokens == 1234 and context.turn_model_calls == 1
    begin_turn(context, "next request")
    assert context.turn_tokens == 0 and context.turn_stop == "" and context.turn_refused == {}


def test_config_defaults_and_checks(tmp_path):
    from champion.core.config import DEFAULTS
    assert DEFAULTS["orchestration"]["max_specialist_calls"] == 12
    assert DEFAULTS["orchestration"]["max_turn_tokens"] == 300000
    assert DEFAULTS["execution"]["scripts"]["max_runs_per_task"] == 3  # the separate script-run limit


def test_other_inputs_are_another_call(context):
    begin_turn(context, "x")

    async def not_run():
        return "Not run: an input is not readable"
    a = call(context, not_run, {"path": "model_x.py", "requested_inputs": ["model=/a/main.k"]})
    b = call(context, not_run, {"path": "model_x.py", "requested_inputs": ["model=/b/main.k"]})
    assert a.startswith("Not run:") and b.startswith("Not run:")


def test_cr24_9_model_replay_bounds_aged_lookup_context():
    """Replay the observed sizes, not invented live usage. Keep latest evidence and all result output."""
    import copy
    import json
    from agents.run_config import ModelInputData, CallModelData
    from champion.specialists.pydyna import MODEL

    config = orch.nested_run_config(None, MODEL)
    callback = config.call_model_input_filter
    assert callback is not None, "Model has no per-call context compaction"
    sizes = [2346, 7768, 12000, 3035]
    history, before, after = [], 0, 0
    for i in range(18):
        name = "lookup_keyword" if i < 4 else "model_preview"
        size = sizes[i] if i < 4 else 4000
        history += [{"type": "function_call", "name": name, "arguments": json.dumps({"index": i}), "call_id": str(i)},
                    {"type": "function_call_output", "call_id": str(i), "output": (f"evidence-{i} " * size)[:size]}]
        original = copy.deepcopy(history)
        result = callback(CallModelData(ModelInputData(copy.deepcopy(history), "engineering instructions"), None, None))
        before += len(json.dumps(history))
        after += len(json.dumps(result.input))
        assert history == original and result.input[-1] == history[-1]
        assert [x.get("call_id") for x in result.input] == [x.get("call_id") for x in history]
    assert after < before * .55, (before, after)
    result_item = {"type": "function_call_output", "call_id": "run", "output": "result.json: checked\n" + "N" * 30000}
    protected = history + [{"type": "function_call", "name": "run_model_script", "arguments": "{}", "call_id": "run"}, result_item]
    result = callback(CallModelData(ModelInputData(protected, "general engineering"), None, None))
    assert result.input[-1] == result_item and result.instructions == "general engineering"


def test_cr24_9_model_instructions_prefer_compact_layout_and_script_repair():
    from champion.specialists.pydyna import MODEL
    instructions = MODEL.instructions
    assert "keyword_fields before lookup_keyword" in instructions
    assert "Reuse" in instructions and "expected_sha256" in instructions
    assert "Do not repeat identical model_preview" in instructions
    assert "nodes, elements" in instructions or "any engineering" in instructions

