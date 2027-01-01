"""CR-23.7 (T1.5a, 9 Dec 2026): model-content questions go to PyDyna with the user's words; a follow-up that
names no file gets a Champion note with the model file named earlier; unrelated messages are not routed."""

import inspect

import pytest

from champion.agents.orchestrator import BASE_INSTRUCTIONS, route_choice
from champion.core.context import ChampionContext
from champion.core.runtime import ChampionRuntime, model_note
from champion.specialists.registry import load_builtin_specialists, registered_specialists

load_builtin_specialists()
SPECS = registered_specialists()
ROUTES = [(s.tool_name, s.route_patterns) for s in SPECS if s.route_patterns]
NAMES = {s.tool_name for s in SPECS}
PYDYNA = next(s.tool_name for s in SPECS if s.name == "pydyna")

MODEL_QUESTIONS = [
    "Extract all materials from /data/car/main.key with their IDs and include file",
    "how many nodes, elements and parts are in ~/models/x.k?",
    "Which include file contains material 12 in /nobackup/u/EJ/G_510_FR-SUSP_B1_S02.key",
    "show the include-file hierarchy of /data/car/main.k",
    "find missing material references in /data/a.dyn",
]
NOT_MODEL = [
    "copy /data/car/main.key to /tmp/backup", "zip all .key files in /data", "how big is /data/car/main.key",
    "what is a node in finite elements", "list the files in /data/car", "delete /data/old.k",
]


@pytest.mark.parametrize("text", MODEL_QUESTIONS)
def test_model_questions_route_to_pydyna(text):
    assert route_choice(text, ROUTES, NAMES) == PYDYNA


@pytest.mark.parametrize("text", NOT_MODEL)
def test_unrelated_messages_are_not_routed_to_pydyna(text):
    assert route_choice(text, ROUTES, NAMES) != PYDYNA


def test_a_follow_up_gets_the_model_file_named_earlier(tmp_path):
    from test_m3_scripts import context, make  # F9: only existing, readable files are registered

    config, work = make(tmp_path)
    ctx = context(config)
    for name in ("a/main.key", "b.k", *(f"m/{i}.k" for i in range(5))):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text("*KEYWORD\n*END\n")
    main = str(work / "a" / "main.key")
    assert model_note(ctx, f"Which materials are in {main}?") == ""
    note = model_note(ctx, "can you extract how many nodes are there")
    assert "Champion note, not typed by the user" in note and main in note
    assert route_choice("can you extract how many nodes are there" + note, ROUTES, NAMES) == PYDYNA
    assert model_note(ctx, "what time is it") == ""                         # no content word: no note
    model_note(ctx, f"parts in {work / 'b.k'}")
    assert str(work / "b.k") in model_note(ctx, "and the materials?")      # the newest file
    for i in range(5):
        model_note(ctx, f"nodes in {work / 'm' / f'{i}.k'}")
    assert len(ctx.recent_model_files) == 3


def test_the_orchestrator_rule_and_the_runtime_wiring():
    assert "CR-23.7" in BASE_INSTRUCTIONS and "made up" in BASE_INSTRUCTIONS
    source = inspect.getsource(ChampionRuntime.ask)
    assert "model_note(self.context, text)" in source
    # CR-24.10: confirmations route using the original task, ordinary turns keep their own words.
    assert "route_text = routing_request(self.context)" in source and "route_text + note" in source
