"""T1.5a-M0.4 (AM4): the Model sub-agent - model questions reach it word for word; its tools; general rules."""

import pytest

from champion.agents.orchestrator import route_choice
from champion.specialists.pydyna import MODEL, PYDYNA
from champion.specialists.registry import check_spec

MEMBER_ROUTES = [(m.tool_name, m.route_patterns) for m in PYDYNA.members if m.route_patterns]
NAMES = {m.tool_name for m in PYDYNA.members}

QUESTIONS = [
    "Extract all materials from /data/car/main.key with their material ID, keyword type and include file",
    "Count parts, nodes and elements in ~/m/model.k",
    "Which include file contains material 12 in /data/car/main.key?",
    "Show the include-file hierarchy of /data/car/main.k",
    "Find missing material references in /data/car/main.dyn",
]


@pytest.mark.parametrize("text", QUESTIONS)
def test_model_questions_go_to_the_model_sub_agent(text):
    assert route_choice(text, MEMBER_ROUTES, NAMES) == MODEL.tool_name


def test_keyword_questions_without_a_model_file_stay_with_keyword():
    keyword = next(m.tool_name for m in PYDYNA.members if m.name == "pydyna_keyword")
    assert route_choice("which fields does *MAT_024 have", MEMBER_ROUTES, NAMES) == keyword
    assert route_choice("which fields does *MAT_024 have in /m/main.k", MEMBER_ROUTES, NAMES) != keyword


def test_the_model_sub_agent_has_the_workflow_tools_and_no_dpf_run():
    names = {getattr(t, "name", "") for t in MODEL.tools}
    assert {"model_files", "run_model_script", "lookup_keyword", "file_create", "file_edit"} <= names
    assert not names & {"run_dpf_script", "run_pydyna_script", "shell_run"}
    assert check_spec(PYDYNA) == []


def test_the_instructions_are_general_and_report_what_was_not_read():
    text = MODEL.instructions
    assert "You decide the method each time" in text  # CR-24.8: tool first, script when needed
    assert "NOT READ" in text and "Engineering correctness: not verified" in text
    assert "3 runs per user" in text and "never guess field positions" in text
