"""M3b: the script reviewer - typed verdict, fail closed, records keyed by the script hash and request."""

import json

import pytest
import yaml
from fake_model import FakeModel, text

from champion.core.config import ConfigError, load_config
from champion.core.context import ChampionContext
from champion.core.runtime import check_agent_model_names
from sandbox_mode import SANDBOX

from champion.execution import review, scripts
from champion.execution.review import model_reviewer, parse
from champion.execution.scripts import ScriptRun, host_python, run_script
from champion.storage.audit import AuditLog

GOOD = "from pathlib import Path\nPath('out.txt').write_text('done\\n')\nprint('ok')\n"
ALLOW = json.dumps({"decision": "allow", "intent_matches": True, "reasons": ["writes out.txt in the run folder"]})
DENY = json.dumps({"decision": "deny", "intent_matches": True, "reasons": ["reads ~/.ssh/id_rsa"]})


def make(tmp_path, scripts_section=None, agents=None):
    work = (tmp_path / "work").resolve()
    work.mkdir(parents=True, exist_ok=True)
    section = {"python": None, "env": ["LD_LIBRARY_PATH"], "runs_folder": "champion_runs", "review": True,
               "reviews_folder": str(tmp_path / "reviews"), "sandbox": SANDBOX, **(scripts_section or {})}
    data = {"llm": {"model_id": "m"}, "execution": {"working_directory": str(work), "scripts": section}}
    if agents:
        data["agents"] = agents
    folder = tmp_path / "config"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.yaml").write_text(yaml.safe_dump(data))
    return load_config(folder / "config.yaml", env={}, cwd=tmp_path), work


@pytest.fixture
def setup(tmp_path):
    config, work = make(tmp_path)
    asked = []
    ctx = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    ctx.approver = lambda request: asked.append(request) or True
    ctx.user_request = "Write done into out.txt with a script and run it"
    (work / "job.py").write_text(GOOD)
    return ctx, work, asked, tmp_path


def spec(ctx, model):
    return ScriptRun("run_python_script", host_python(ctx), reviewer=model_reviewer(ctx, model=model))


def runs(work):
    root = work / "champion_runs"
    return sorted(root.iterdir()) if root.exists() else []


def test_allow_puts_the_reasons_in_the_prompt_and_the_record_is_reused(setup):
    ctx, work, asked, tmp_path = setup
    model = FakeModel([text(ALLOW)])
    out = run_script(ctx, "job.py", spec(ctx, model))
    assert "Run: PASSED" in out and len(asked) == 1 and len(model.calls) == 1
    assert "reviewer: allow (writes out.txt in the run folder)" in asked[0].note
    prompt = str(model.calls[0]["input"])
    assert ctx.user_request in prompt and "Path('out.txt')" in prompt and model.calls[0]["tools"] == []
    [record] = list((tmp_path / "reviews").iterdir())
    assert json.loads(record.read_text())["sha256"] == scripts._sha(GOOD.encode())
    out = run_script(ctx, "job.py", spec(ctx, FakeModel([])))  # no model call: the record answers
    assert "Run: PASSED" in out and "earlier review of this code and request" in asked[1].note
    ctx.user_request = "Something else"  # another request: reviewed again
    model = FakeModel([text(ALLOW)])
    out = run_script(ctx, "job.py", spec(ctx, model))
    assert "Run: PASSED" in out and len(model.calls) == 1 and len(list((tmp_path / "reviews").iterdir())) == 2


@pytest.mark.parametrize("answer, word", [
    (DENY, "reads ~/.ssh/id_rsa"),
    (json.dumps({"decision": "allow", "intent_matches": False, "reasons": ["deletes a deck"]}),
     "does not match the request"),
    ("Looks fine to me!", "not the expected JSON verdict"),
    (json.dumps({"decision": "maybe", "intent_matches": True, "reasons": []}), "not the expected JSON verdict"),
])
def test_deny_mismatch_and_bad_answers_refuse_before_any_prompt(setup, answer, word):
    ctx, work, asked, tmp_path = setup
    out = run_script(ctx, "job.py", spec(ctx, FakeModel([text(answer)])))
    assert out.startswith("Not run: the script reviewer refused job.py") and word in out
    assert asked == [] and runs(work) == []


def test_a_failed_reviewer_call_refuses_and_is_not_recorded(setup):
    ctx, work, asked, tmp_path = setup
    out = run_script(ctx, "job.py", spec(ctx, FakeModel([])))  # the model raises
    assert "could not be asked" in out and "fail closed" in out and asked == [] and runs(work) == []
    assert not (tmp_path / "reviews").exists()
    out = run_script(ctx, "job.py", spec(ctx, FakeModel([text("no json")])))
    assert "not the expected JSON verdict" in out and not (tmp_path / "reviews").exists()


def test_static_errors_are_refused_before_the_reviewer(setup):
    ctx, work, asked, tmp_path = setup
    (work / "bad.py").write_text("import subprocess\n")
    model = FakeModel([text(ALLOW)])
    assert run_script(ctx, "bad.py", spec(ctx, model)).startswith("Not run: the static check") and model.calls == []


def test_parse_keeps_at_most_five_reasons_and_the_switch(tmp_path):
    verdict = parse("Here: " + json.dumps({"decision": "allow", "intent_matches": True, "reasons": list("abcdefg")}))
    assert verdict.decision == "allow" and verdict.reasons == list("abcde")
    config, work = make(tmp_path / "off", {"review": False})
    ctx = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    assert scripts.default_reviewer(ctx) is None
    config, work = make(tmp_path / "on")
    assert callable(scripts.default_reviewer(ChampionContext.from_config(config, level="1.2", audit=AuditLog())))


def test_config_and_the_reviewer_model_name(tmp_path):
    with pytest.raises(ConfigError, match="reviews_folder"):
        make(tmp_path / "bad", {"reviews_folder": "reviews"})
    config, work = make(tmp_path / "ok", agents={"script_reviewer": {"model_id": "atlas/gpt-oss-120b"}})
    check_agent_model_names(config)  # a known agent name
    from champion.core.config import agent_model_id
    assert agent_model_id(config, review.NAME) == "atlas/gpt-oss-120b"



def test_facts_from_champion_reach_the_prompt_and_a_cached_deny_without_them_is_not_reused(setup):
    import dataclasses
    ctx, work, asked, tmp_path = setup
    denied = run_script(ctx, "job.py", spec(ctx, FakeModel([text(DENY)])))
    assert "Not run: the script reviewer refused" in denied
    model = FakeModel([text(ALLOW)])
    facts = "Champion connects the script to its own server before it runs."
    told = dataclasses.replace(spec(ctx, model), review_notes=lambda c, script: facts)
    out = run_script(ctx, "job.py", told)
    assert "Run: PASSED" in out and len(model.calls) == 1  # reviewed again: the facts are in the record key
    prompt = str(model.calls[0]["input"])
    assert "Facts from Champion (trusted):" in prompt and facts in prompt
    assert len(list((tmp_path / "reviews").iterdir())) == 2
    assert "Facts from Champion" in review.INSTRUCTIONS and review.RULES_VERSION == "m3b-2"
