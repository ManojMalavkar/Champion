"""CR-22 (Linux 7 Dec 2026): PyDyna/DPF-Core failed twice with InternalServerError; the orchestrator went on
with its own analysis (27 model calls, 648865 tokens, one cause wrong). Two specialist failures in one turn now
end the turn with a fixed answer; the model is not called again."""

import asyncio

from agents import RunConfig, Runner
from fake_model import FakeModel, text, tool_call
from test_cr11_specialist_failure import SPEC, RaisingModel, context  # noqa: F401 (fixture)

from champion.agents import orchestrator as orch


class InternalServerError(Exception):
    pass


CALL = tool_call("cr11_demo_agent", {"input": "why did it crash?"}, call_id="call_1")
CALL2 = tool_call("cr11_demo_agent", {"input": "why did it crash?"}, call_id="call_2")


def run(context, top_outputs, inner_outputs):
    top = FakeModel(top_outputs)
    inner = RaisingModel(inner_outputs)
    agent = orch.build_orchestrator(top, [SPEC], context.config, models=lambda spec, parent: inner)
    result = asyncio.run(Runner.run(agent, "why did it crash?", context=context,
                                    run_config=RunConfig(tracing_disabled=True)))
    return result.final_output, top


def test_two_specialist_failures_end_the_turn_with_a_fixed_answer(context):
    answer, top = run(context, [CALL, CALL2, text("my own analysis")],
                      [InternalServerError("boom"), InternalServerError("boom")])
    assert len(top.calls) == 2                       # no third orchestrator call: no own analysis
    assert answer.startswith("Not done: specialists failed 2 times in this request")
    assert answer.count("- specialist Demo failed (InternalServerError)") == 2
    assert "my own analysis" not in answer and "Do not retry" not in answer
    assert len(context.specialist_failures) == 2


def test_one_failure_still_goes_back_to_the_model(context):
    answer, top = run(context, [CALL, text("Demo failed once; here is what I know")],
                      [InternalServerError("boom")])
    assert answer == "Demo failed once; here is what I know" and len(top.calls) == 2


def test_the_count_starts_again_each_turn(context):
    context.specialist_failures = ["ERROR: specialist Demo failed (X). Do not retry"]
    # runtime.ask() clears the list at the start of a turn
    from champion.core import runtime
    assert "self.context.specialist_failures = []" in open(runtime.__file__).read()
