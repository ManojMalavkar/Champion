"""T1.2.5: deck checks in check_pydyna_script (Linux 28-29 Nov 2026 shell-part runs)."""

import json

import pytest

from champion.specialists.pydyna import deck_check as dc
from champion.specialists.pydyna import templates as tpl

HEAD = "import pandas as pd\nfrom ansys.dyna.core import Deck\nfrom ansys.dyna.core import keywords as kwd\n\ndeck = Deck()\n"
SHELL_REQUEST = "Write a PyDyna script shell_part.py that builds a deck with one shell part: steel *MAT_024, 1.5 mm."


def shells(n1, n2, n3, n4, eid=(1,)):
    return (HEAD + "deck.append(kwd.ElementShell(elements=pd.DataFrame({"
            f"\"eid\": {list(eid)}, \"pid\": {[1] * len(eid)}, \"n1\": {n1}, \"n2\": {n2}, \"n3\": {n3}, \"n4\": {n4}}})))\n")


def codes(text, request=SHELL_REQUEST):
    return [(i.severity, i.code) for i in dc.deck_issues(text, request)]


def test_the_linux_element_with_two_distinct_nodes_is_an_error():
    issues = dc.deck_issues(shells([1], [2], [2], [2], eid=(7,)), SHELL_REQUEST)
    assert [(i.severity, i.code) for i in issues] == [("error", "degenerate-shell")]
    assert "eid 7 has 2 distinct node(s) (n1..n4 = 1, 2, 2, 2)" in issues[0].message and issues[0].line == 6


@pytest.mark.parametrize("n1, n2, n3, n4", [([1], [2], [3], [4]), ([1], [2], [3], [3])])
def test_quads_and_triangles_are_fine(n1, n2, n3, n4):
    assert codes(shells(n1, n2, n3, n4)) == []


def test_every_bad_row_is_reported_and_zero_is_no_node():
    text = shells([1, 5, 9], [2, 6, 9], [3, 0, 9], [4, 0, 9], eid=(1, 2, 3))
    assert [i.message.split(" has")[0] for i in dc.deck_issues(text, SHELL_REQUEST)] == [
        "*ELEMENT_SHELL eid 2", "*ELEMENT_SHELL eid 3"]


def test_nodes_that_are_not_literals_are_not_judged():
    assert codes(HEAD + "N = [1]\ndeck.append(kwd.ElementShell(elements=pd.DataFrame({\"n1\": N, \"n2\": N})))\n") == []


def test_control_database_and_title_not_in_the_request_are_warnings():
    text = HEAD + ("deck.title = \"x\"\ndeck.extend([kwd.ControlTermination(endtim=0.01), kwd.DatabaseGlstat(dt=1e-4),\n"
                   "             kwd.DatabaseGlstat(dt=2e-4), kwd.Mat024(mid=1)])\n")
    issues = dc.deck_issues(text, SHELL_REQUEST)
    assert [(i.severity, i.code, i.message.split(" ")[0]) for i in issues] == [
        ("warning", "not-requested", "deck.title"), ("warning", "not-requested", "*CONTROL_TERMINATION"),
        ("warning", "not-requested", "*DATABASE_GLSTAT")]  # once per class


@pytest.mark.parametrize("request_text", [
    "a shell part with a title and *CONTROL_TERMINATION and *DATABASE_GLSTAT",
    "shell part, termination time 10 ms, glstat output, title Crash",
    "shell part with control cards and database output, title please",
    "a deck skeleton for a shell part",
])
def test_named_in_the_request_is_fine(request_text):
    text = HEAD + "deck.title = \"x\"\ndeck.extend([kwd.ControlTermination(endtim=0.01), kwd.DatabaseGlstat(dt=1e-4)])\n"
    assert codes(text, request_text) == []


def test_no_request_no_request_warnings():
    text = HEAD + "deck.title = \"x\"\ndeck.append(kwd.ControlTermination(endtim=0.01))\n"
    assert codes(text, "") == []


def test_keyword_names():
    assert dc.keyword_name("ControlTermination") == "*CONTROL_TERMINATION"
    assert dc.keyword_name("DatabaseBinaryD3Plot") == "*DATABASE_BINARY_D3PLOT"


def test_the_result_counts_and_ok_follow_the_deck_issues():
    base = {"ok": True, "errors": 0, "warnings": 0, "issues": [], "note": "API."}
    result = dc.add_deck_issues(base, shells([1], [2], [2], [2]), SHELL_REQUEST)
    assert (result["ok"], result["errors"], result["warnings"]) == (False, 1, 0) and "T1.2.5" in result["note"]
    syntax = {**base, "ok": False, "errors": 1, "issues": [{"line": 1, "column": 0, "severity": "error",
                                                          "code": "syntax", "message": "x"}]}
    assert dc.add_deck_issues(syntax, "def (", SHELL_REQUEST) is syntax


def test_the_shell_part_template_has_no_unrequested_title_and_the_skeleton_is_fine():
    assert codes(tpl.MATERIAL_SECTION_PART.code) == []
    assert codes(tpl.DECK_SKELETON.code, "Write a deck skeleton.") == []


def test_the_tool_adds_deck_issues_with_the_users_words(tmp_path):
    from types import SimpleNamespace

    from champion.specialists.pydyna import tools as pt
    context = SimpleNamespace(user_request=SHELL_REQUEST)
    out = json.loads(pt.script_check(context, pt.installed_catalog(), code=shells([1], [2], [2], [2]),
                                     deck_rules=True))
    assert [i["code"] for i in out["issues"]] == ["degenerate-shell"] and out["ok"] is False
    plain = json.loads(pt.script_check(context, pt.installed_catalog(), code=shells([1], [2], [2], [2])))
    assert plain["issues"] == []  # check_dpf_script and other callers: no deck rules



def test_check_pydyna_script_uses_the_users_words(tmp_path):
    import asyncio

    from agents.tool_context import ToolContext
    from agents.usage import Usage

    from champion.core.config import load_config
    from champion.core.context import ChampionContext
    from champion.specialists.pydyna import tools as pt
    from champion.storage.audit import AuditLog
    (tmp_path / "work").mkdir()
    (tmp_path / "c.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n")
    context = ChampionContext.from_config(load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path), level="1.1",
                                          audit=AuditLog())
    text = HEAD + "deck.title = \"x\"\n"
    for request, expected in ((SHELL_REQUEST, ["not-requested"]), ("one shell part with a title", [])):
        context.user_request = request
        raw = json.dumps({"code": text})
        tc = ToolContext(context, usage=Usage(), tool_name="check_pydyna_script", tool_call_id="t1", tool_arguments=raw)
        out = asyncio.run(pt.check_pydyna_script.on_invoke_tool(tc, raw))
        assert [i["code"] for i in json.loads(out)["issues"]] == expected
