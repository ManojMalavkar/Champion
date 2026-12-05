"""T1.4g: PyDyna deck scripts run with M3 (check, installed-API check, approval, run folder)."""

import re

import pytest
import yaml
from sandbox_mode import SANDBOX

from champion.core.config import load_config
from champion.core.context import ChampionContext
from champion.execution.scripts import ScriptRun, host_python, python_findings, run_script
from champion.specialists.pydyna import CODE, DPF_CORE, DPF_POST, KEYWORD, PYDYNA
from champion.specialists.pydyna import templates as tpl
from champion.specialists.pydyna.tools import pydyna_run_findings
from champion.storage.audit import AuditLog

try:
    import ansys.dyna.core  # noqa: F401
    REAL = True
except Exception:  # noqa: BLE001
    REAL = False
real_only = pytest.mark.skipif(not REAL, reason="ansys-dyna-core is not installed")

ROUTES = {  # words -> the one sub-agent that gets them word for word
    "Run the PyDyna script build_deck.py": "pydyna_code", "run my PyDyna script shell_part.py": "pydyna_code",
    "Run the deck script build_deck.py": "pydyna_code", "Execute the pydyna build_deck.py": "pydyna_code",
    "Run energies.py.": "pydyna_dpf_core", "run energies.py": "pydyna_dpf_core",
    "Run the PyDPF-Post script post.py": "pydyna_dpf_post",
    "Write a PyDyna script shell_part.py": "pydyna_code", "check my PyDyna script build_deck.py": "pydyna_code",
    "Run build_deck.py": "pydyna_dpf_core",  # no PyDyna word: DPF-Core, whose refusal names run_pydyna_script
}


@pytest.mark.parametrize("words", sorted(ROUTES))
def test_run_requests_with_pydyna_or_deck_go_to_code(words):
    assert any(re.search(p, words) for p in PYDYNA.route_patterns)
    members = [s.name for s in (KEYWORD, CODE, DPF_POST, DPF_CORE) if any(re.search(p, words) for p in s.route_patterns)]
    assert members == [ROUTES[words]]


def test_only_pydyna_scripts_are_run_and_a_dpf_script_is_pointed_to_its_tool():
    [finding] = pydyna_run_findings("print('hello')\n")
    assert finding.level == "error" and "not a PyDyna script" in finding.message
    [finding] = pydyna_run_findings("from ansys.dpf import core as dpf\n")
    assert "a PyDPF script runs with run_dpf_script" in finding.message


@pytest.fixture
def setup(tmp_path):
    work = (tmp_path / "work").resolve()
    work.mkdir()
    data = {"llm": {"model_id": "m"}, "execution": {"working_directory": str(work),
                                                    "scripts": {"sandbox": SANDBOX}}}  # M3e: bwrap where it works
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(data))
    config = load_config(tmp_path / "config.yaml", env={}, cwd=tmp_path)
    asked = []
    ctx = ChampionContext.from_config(config, level="1.2", audit=AuditLog())
    ctx.approver = lambda request: asked.append(request) or True
    return ctx, work, asked


def spec(ctx):
    return ScriptRun("run_pydyna_script", host_python(ctx, name="host Python (PyDyna)"), (pydyna_run_findings,),
                     note="PyDyna deck script; the deck is written in the run folder")


@pytest.mark.parametrize("name", tpl.names())
def test_the_templates_pass_the_m3_static_check(name):
    assert [f for f in python_findings(tpl.get(name).code) if f.level == "error"] == []


@real_only
@pytest.mark.parametrize("name", tpl.names())
def test_a_template_script_runs_and_writes_its_deck_in_the_run_folder(setup, name):
    ctx, work, asked = setup
    (work / "build_deck.py").write_text(tpl.get(name).code)
    out = run_script(ctx, "build_deck.py", spec(ctx))
    assert "Run: PASSED" in out, out
    assert len(asked) == 1 and "PyDyna deck script" in asked[0].note and "SHA-256" in asked[0].note
    [run] = sorted((work / "champion_runs").iterdir())
    decks = [p for p in run.rglob("*.k")]
    assert decks and all(p.read_text().lstrip().startswith(("*KEYWORD", "$")) for p in decks), out
    assert not list(work.glob("*.k"))  # nothing next to the script
    assert f"{decks[0].name}: " in out and " lines; first " in out


@real_only
def test_an_api_error_is_refused_before_any_prompt(setup):
    ctx, work, asked = setup
    (work / "bad_deck.py").write_text("from ansys.dyna.core import keywords as kwd\nkwd.NoSuchKeyword()\n")
    out = run_script(ctx, "bad_deck.py", spec(ctx))
    assert out.startswith("Not run: the static check found") and "check_pydyna_script" in out and asked == []
