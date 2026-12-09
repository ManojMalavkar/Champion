"""CR-24.2 (AM5 round 1, Linux 9 Dec 2026): "sorry somthing typo, I wanted to say yes" lost the task - the reviewer
and the specialists saw only these words. A short confirmation keeps the earlier task; a reviewer refusal is never
overridden by a confirmation."""

import json

import pytest
from fake_model import FakeModel, text

from champion.agents.orchestrator import with_original_task
from champion.core.context import ChampionContext
from champion.core.requests import begin_turn, is_confirmation, request_words
from champion.execution.review import model_reviewer
from champion.execution.scripts import ScriptRun, host_python, run_script
from champion.storage.audit import AuditLog
from test_m3b_review import ALLOW, DENY, GOOD, make

TASK = "Extract all materials from /data/am5/model/main.k with their material ID, keyword type and include file."


@pytest.mark.parametrize("words", ["yes", "y", "OK go ahead", "sorry somthing typo, I wanted to say yes",
                                   "Yes please, run it", "that's right"])
def test_confirmations(words):
    assert is_confirmation(words)


@pytest.mark.parametrize("words", ["no", "Show the include hierarchy of /data/am5/model/main.k", "",
                                   "yes, and also count the nodes in /data/b.k", "why did it fail?",
                                   "Which parts reference undefined materials in the model I named before " * 2])
def test_not_confirmations(words):
    assert not is_confirmation(words)


def test_a_confirmation_keeps_the_task_and_its_run_count_and_a_new_request_resets_them(tmp_path):
    config, work = make(tmp_path)
    ctx = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    assert begin_turn(ctx, TASK) is False and ctx.task_request == TASK
    ctx.task_runs.append("run 1")
    assert begin_turn(ctx, "sorry somthing typo, I wanted to say yes") is True
    assert ctx.user_request.startswith("sorry") and ctx.task_request == TASK and ctx.task_runs == ["run 1"]
    words = request_words(ctx)
    assert words.startswith("sorry somthing typo") and words.endswith(TASK) and "confirms" in words
    sent = json.loads(with_original_task(json.dumps({"input": "Run it"}), words, "The user's request"))["input"]
    assert TASK in sent
    assert begin_turn(ctx, "Show the include hierarchy of /data/am5/model/main.k") is False
    assert ctx.task_runs == [] and request_words(ctx) == ctx.user_request


def setup_run(tmp_path, answers):
    config, work = make(tmp_path)
    ctx = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    asked = []
    ctx.approver = lambda request: asked.append(request) or True
    (work / "job.py").write_text(GOOD)
    model = FakeModel([text(a) for a in answers])
    spec = ScriptRun("run_python_script", host_python(ctx), reviewer=model_reviewer(ctx, model=model))
    return ctx, spec, model, asked


def test_the_reviewer_gets_the_confirmed_task(tmp_path):
    ctx, spec, model, asked = setup_run(tmp_path, [ALLOW])
    begin_turn(ctx, "Write done into out.txt with a script and run it")
    begin_turn(ctx, "yes")
    out = run_script(ctx, "job.py", spec)
    assert "Run: PASSED" in out and "Write done into out.txt" in str(model.calls[0]["input"])


def test_a_confirmation_never_overrides_a_reviewer_refusal(tmp_path):
    ctx, spec, model, asked = setup_run(tmp_path, [DENY, ALLOW])
    begin_turn(ctx, "Write done into out.txt with a script and run it")
    first = run_script(ctx, "job.py", spec)
    assert first.startswith("Not run: the script reviewer refused job.py")
    begin_turn(ctx, "yes, I confirm")
    again = run_script(ctx, "job.py", spec)
    assert "A confirmation does not override a reviewer refusal" in again and "reads ~/.ssh/id_rsa" in again
    assert len(model.calls) == 1 and asked == []  # no new review, no prompt, nothing ran
