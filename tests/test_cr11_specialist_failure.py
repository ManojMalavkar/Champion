"""CR-11: a failed specialist says why (ModelBehaviorError only) and which files it changed first.

Live run 28 Nov 2026 (Linux, track/pydyna 764bc5e): PyDyna/Code created shell_part.py, then the PyDyna
group failed with ModelBehaviorError; the reason was in no log or audit row, and Champion told the
user the script could not be created although /changes listed it.
"""

import asyncio
import json

import pytest
from agents import RunConfig, Runner
from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.context import ChampionContext
from champion.specialists.base import SpecialistSpec
from champion.storage.audit import AuditLog
from champion.tools.edit import file_create


class RaisingModel(FakeModel):
    """FakeModel whose scripted output may be an exception: raised instead of answered."""

    async def get_response(self, *args, **kwargs):
        if self.outputs and isinstance(self.outputs[0], Exception):
            raise self.outputs.pop(0)
        return await super().get_response(*args, **kwargs)


@pytest.fixture
def context(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    folder = tmp_path / "cfg"
    folder.mkdir()
    (folder / "config.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n")
    config = load_config(folder / "config.yaml", env={}, cwd=tmp_path)
    return ChampionContext.from_config(config, level="1.2", audit=AuditLog())


SPEC = SpecialistSpec(name="cr11_demo", title="Demo", description="Writes files.", instructions="Write it.",
                      tools=(file_create,))
WHY = "Tool check_pydyna_script not found in agent Demo"


def run_turn(context, specialist_outputs):
    top = FakeModel([tool_call("cr11_demo_agent", {"input": "write x.py"}), text("reply")])
    inner = RaisingModel(specialist_outputs)
    agent = orch.build_orchestrator(top, [SPEC], context.config, models=lambda spec, parent: inner)
    asyncio.run(Runner.run(agent, "write x.py", context=context, run_config=RunConfig(tracing_disabled=True)))
    return json.dumps(top.calls[1]["input"], default=str)  # what the orchestrator got back


def test_a_model_error_after_a_write_says_why_and_lists_the_file(context):
    seen = run_turn(context, [tool_call("file_create", {"path": "x.py", "content": "x = 1\n"}),
                              ModelBehaviorError(WHY)])
    assert (context.working_directory / "x.py").exists()
    assert f"ERROR: specialist Demo failed (ModelBehaviorError: {WHY}). Do not retry" in seen
    assert "Changes made before the failure (they stay; /changes lists them, /undo removes them): " \
           "created x.py (by Demo). Tell the user about them; never say that nothing was created" in seen
    row = next(r for r in context.audit.recent(20) if r["tool"] == "cr11_demo_agent")
    assert row["decision"] == "error" and WHY in row["reason"]  # the reason is in the audit row


def test_no_change_no_note(context):
    seen = run_turn(context, [ModelBehaviorError(WHY)])
    assert f"(ModelBehaviorError: {WHY})" in seen and "Changes made before the failure" not in seen


def test_other_errors_keep_only_the_type():
    failure = orch.specialist_failure(SPEC, 20)
    out = failure(None, RuntimeError("https://secret.example/v1?key=abc"))
    assert out == "ERROR: specialist Demo failed (RuntimeError). Do not retry the same task unchanged; tell the user."
    assert "used all 20 max turns" in failure(None, MaxTurnsExceeded("x"))


def test_the_reason_is_one_short_line():
    detail = orch.failure_detail(ModelBehaviorError("Invalid JSON input for tool x:\n" + "{" * 1000))
    assert "\n" not in detail and len(detail) == 2 + orch.FAILURE_DETAIL_CHARS and detail.endswith("...")
    assert orch.failure_detail(ModelBehaviorError("")) == ""


def test_the_rules_say_to_report_the_changes():
    assert "never say that nothing was created or changed" in orch.orchestrator_instructions([SPEC])
    assert "include that line in your answer" in orch.GROUP_RULES
