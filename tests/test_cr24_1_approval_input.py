"""CR-24.1 (AM5 round 1, Linux 9 Dec 2026: the answer "^[[Cy" - an arrow key, then y - counted as "no" and the
run was lost): only y / yes / n / no (or an empty answer = the default no) are answers; anything else is asked
again, at most APPROVAL_ASKS times, then it is no. Tool lines keep whole lines of an error (no cut header)."""

from champion.chat import APPROVAL_ASKS, format_event, make_approver
from champion.core.hooks import ToolEvent


class Request:
    def describe(self):
        return "Approval needed (check) for run_model_script:"


def approve(replies):
    out, answers = [], iter(replies)
    approver = make_approver(lambda prompt: next(answers), out.append)
    return approver(Request()), out


def test_an_arrow_key_before_y_asks_again_and_y_then_approves():
    approved, out = approve(["\x1b[Cy", "y"])
    assert approved is True
    assert any("not a valid answer" in line for line in out) and out[-1] == "  approved"


def test_valid_answers():
    for reply, want in (("y", True), ("YES", True), (" yes ", True), ("n", False), ("No", False), ("", False)):
        assert approve([reply])[0] is want, reply


def test_malformed_answers_end_as_no_after_the_limit_and_nothing_else_is_read():
    replies = ["maybe"] * APPROVAL_ASKS + ["y"]
    approved, out = approve(replies)
    assert approved is False and out[-1] == "  not approved; nothing was run"
    assert sum("not a valid answer" in line for line in out) == APPROVAL_ASKS - 1


def test_an_error_line_shows_whole_lines_only():
    text = ("ERROR: specialist PyDyna/Code failed (InternalServerError). Do not retry the same task unchanged; "
            "tell the user.\n\n[PyDyna/Code's answer, passed on unchanged by PyDyna]")
    line = format_event(ToolEvent("end", "Champion", "pydyna_agent", "{}", result_preview=text[:200],
                                  result_chars=len(text)))
    assert "passed on unchanged by" not in line
    assert line.endswith("tell the user. [+55 more chars]")
