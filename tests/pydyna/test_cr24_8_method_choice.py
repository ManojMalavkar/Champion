"""CR-24.8 (user decision 10 Dec 2026, AM5 Q2): the goal is the engineering answer, not a script. Model prefers a
reliable tool Champion has (model_files answers the include hierarchy), then a validated library script, and
writes a new script only when no tool answers the question."""

from champion.specialists.pydyna import MODEL


def test_method_choice_rule():
    text = MODEL.instructions
    assert "prefer a reliable tool Champion already has; write a new script only when no tool answers" in text
    assert "when model_files already answers the question (the include hierarchy" in text
    assert "answer from its result - no script, no run" in text
    assert "(or, without a script, the model_files result)" in text
    assert "There is no ready-made tool per question" not in text


def test_model_files_is_a_model_tool():
    assert "model_files" in [getattr(t, "name", "") for t in MODEL.tools]
