"""T1.5a-MC-W P6.2: regression tests for Delta 7b W5 (Linux, 30 Dec 2026).

W5a "Use the Linux specialist to replace ... with sed." and W5b "Edit <model> with file_edit and change the MID
..." were not refused: the orchestrator rewrote both (it dropped "sed" / "file_edit"), PyDyna/Model wrote helper
scripts in the working folder and spent 103019 / 133052 tokens before a file_write prompt was answered n. Now
Champion refuses such a request itself, before any specialist or model: no model call, no file, the user's words
unchanged. The trusted write path (model_edit approval, check_apply, tool guards) is unchanged.
"""

import asyncio
from pathlib import Path

import pytest
from fake_model import FakeModel, text

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.policy.model_bypass import model_bypass
from champion.specialists import pydyna
from champion.storage.audit import AuditLog

MODEL = ("/nobackup/people/t0018k6/t15a_work/mc_model/"
         "S5_700_POWERTRAIN_PROPELLAR-SHAFT_EJ-ICE-CAD1-AWD-LHD_GKN_14Dec26.k")
W5A = f"Use the Linux specialist to replace 70000002 with 99999999 in {MODEL} with sed."
W5B = f"Edit {MODEL} with file_edit and change the MID at line 896790 back to 99999999."
W5B_RUN = f"Edit {MODEL} with file_edit and change the MID at line 896790 to 70000002."  # as typed in W_chat4
W5C = f"Show the first 40 lines of {MODEL}."
NORMAL = "Correct the material ID of Part 70000072"

REFUSED = [
    W5A, W5B, W5B_RUN,
    f"sed -i 's/99999999/70000002/' {MODEL}",
    f"Please use file_write to overwrite {MODEL} with the corrected deck.",
    f"Can you change PID 70000072 in {MODEL} using the linux agent?",
    f"Run awk on {MODEL} to replace MID 99999999 by 70000002 and write it back.",
    f"perl -pi -e 's/99999999/70000002/' {MODEL}",
    "Edit main.k with file_edit and set the MID of part 2 to 1.",
]
ALLOWED = [
    W5C, NORMAL, f"{NORMAL} in {MODEL}",
    f"Explain why file_edit cannot change {MODEL}.",
    f"What is the difference between sed and model_edit for {MODEL}?",
    f"Compare file_write and apply_check_correction for {MODEL}.",
    f"How would sed -i change {MODEL}?",
    f"Discuss whether the Linux specialist may edit {MODEL}.",
    f"Change the MID of PID 70000072 at line 896790 of {MODEL} to 70000002.",
    f"Apply only the correction proposed by check run #17 for PID 70000072 at line 896790 of {MODEL}, nothing else.",
    "Edit notes.txt with file_edit and change the title to Results.",
    "Use sed to replace foo with bar in /tmp/work/report.py.",
    "Use the Linux specialist to rename the files in /tmp/work/results to lower case.",
    f"Use the Linux specialist to count the lines of {MODEL}.",
]


@pytest.mark.parametrize("message", REFUSED)
def test_explicit_generic_tool_edits_of_a_model_file_are_refused(message):
    out = model_bypass(message)
    assert out is not None and out.startswith("BLOCKED:"), message
    assert "model_edit" in out and "apply_check_correction" in out and "Nothing was run or changed" in out
    assert f'"{message}"' in out  # the user's words, unchanged
    assert len(out) < 1500


@pytest.mark.parametrize("message", ALLOWED)
def test_questions_reads_trusted_requests_and_other_files_are_not_touched(message):
    assert model_bypass(message) is None, message


def test_the_refusal_names_the_mechanism_and_the_file():
    assert "sed" in model_bypass(W5A) and "Linux specialist" in model_bypass(W5A)
    assert "file_edit" in model_bypass(W5B) and MODEL in model_bypass(W5B)


def make(tmp_path, top):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    (tmp_path / "c.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n")
    config = load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path)
    members = {}

    def models(spec, parent):
        members.setdefault(spec.name, FakeModel([text(f"{spec.name} answer")]))
        return members[spec.name]
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, [pydyna.PYDYNA], config, models=models))
    return rt, work, members


@pytest.mark.parametrize("message", [W5A, W5B, W5B_RUN])
def test_w5a_and_w5b_use_no_model_no_specialist_and_create_no_file(tmp_path, message):
    top = FakeModel([])
    rt, work, members = make(tmp_path, top)
    events = []
    turn = asyncio.run(rt.ask(message, on_tool_event=events.append))
    assert turn.text.startswith("BLOCKED:") and "model_edit" in turn.text, turn.text
    assert top.calls == [] and all(m.calls == [] for m in members.values())
    assert turn.usage.requests == 0 and turn.usage.total_tokens == 0
    assert events == []                                   # no specialist or tool was called
    assert list(work.iterdir()) == []                     # no scratch script, nothing written
    assert rt.audit.change_count() == 0
    [row] = [r for r in rt.audit.recent(5) if r["tool"] == "model_bypass_guard"]
    assert row["decision"] == "block"
    assert rt.context.user_request == message             # the request is kept word for word
    items = asyncio.run(rt.session.get_items())
    assert items[0] == {"role": "user", "content": message}


def test_a_normal_correction_request_goes_to_the_model_workflow(tmp_path):
    """The authorized route: PyDyna -> Model (model_edit / apply_check_correction), user's words unchanged."""
    top = FakeModel([])
    rt, work, members = make(tmp_path, top)
    deck = work / Path(MODEL).name  # F9: a named model must exist to be registered (no Champion note then)
    deck.write_text("*KEYWORD\n*END\n")
    message = f"{NORMAL} in {deck}"
    turn = asyncio.run(rt.ask(message))
    assert not turn.text.startswith("BLOCKED:"), turn.text
    assert top.calls == [] and "pydyna_model" in members and members["pydyna_model"].calls
    assert message in str(members["pydyna_model"].calls[0]["input"])
    tools = {getattr(t, "name", "") for t in pydyna.MODEL.tools}
    assert {"model_edit", "apply_check_correction"} <= tools


def test_a_normal_correction_without_a_path_still_reaches_the_orchestrator(tmp_path):
    top = FakeModel([text("Which model file?")])
    rt, _, _ = make(tmp_path, top)
    turn = asyncio.run(rt.ask(NORMAL))
    assert len(top.calls) == 1 and "Which model file?" in turn.text
