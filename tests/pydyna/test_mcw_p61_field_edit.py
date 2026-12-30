"""T1.5a-MC-W P6.1: apply_check_correction changes only the proposed field value (Linux P6 test, 30 Dec 2026).

F4 applied check run #16 to line 896790 and the line lost its 20 trailing blanks: the check stored the full line,
but apply_check_correction sent model_edit the trimmed new text (_strip). Now Champion builds the new line from
the CURRENT line bytes and changes only the tokens the recorded old / new lines differ in; anything else (layout
change, fields added, several lines) is refused before the approval prompt. D2: the approval preview of a
whole-line edit showed the next, unchanged line as removed and added.
"""

import shutil

import pytest

import test_mcw_correction_history as history
from champion.specialists.pydyna.check_apply import field_edit
from test_mcw_correction_history import check, make, session, sha
from test_t15a_mc_correction import call

LINE = "  70000072  70000072  99999999                             0                    "  # Linux 896790


def outside_equal(a: str, b: str, start: int, end: int) -> bool:
    return a[:start] == b[:start] and a[end:] == b[end:]


def test_the_linux_part_card_changes_only_columns_23_to_30():
    new, how = field_edit(LINE, LINE.rstrip(), LINE.rstrip().replace("99999999", "70000002"))
    assert new == LINE.replace("99999999", "70000002") and len(new) == len(LINE)
    assert outside_equal(LINE, new, 22, 30) and new.endswith(" " * 20)
    assert "columns 23-30" in how


@pytest.mark.parametrize("actual, old, new, expected", [
    ("1\t2\t99\t \t", "1\t2\t99", "1\t2\t11", "1\t2\t11\t \t"),                 # tabs kept
    ("2, 1, 99   ", "2, 1, 99", "2, 1, 1", "2, 1, 1   "),                             # comma-separated
    ("2,1,99", "2,1,99", "2,1,1", "2,1,1"),
    ("       1       1      99   ", "       1       1      99", "       1       1       5",
     "       1       1       5   "),                                                    # shorter, right edge
    ("       1       1       5  ", "       1       1       5", "       1       1    1234",
     "       1       1    1234  "),                                                     # longer, right edge
    ("1         99        ", "1         99", "1         7", "1         7         "),    # left-justified field
])
def test_only_the_changed_value_bytes_change(actual, old, new, expected):
    got, how = field_edit(actual, old, new)
    assert got == expected, how


@pytest.mark.parametrize("old, new, why", [
    ("1 2 99", "1  2 7", "layout"),                                 # spacing changed too
    ("1 2 99", "1 2 99 4", "fields added"),                         # a field added
    ("1 2 99", "Add a *MAT_ definition for MID 99", "fields added"),  # text proposal (older script)
    ("1 2 99\n3 4 5", "1 2 7\n3 4 5", "several lines"),
    ("1 2 99", "1 2 99", "no value"),
])
def test_anything_but_a_value_change_is_refused(old, new, why):
    got, how = field_edit(old.split("\n")[0] + "  ", old, new)
    assert got is None and why in how


def test_trailing_blanks_and_crlf_survive_apply_with_one_approval_and_undo(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "PARTS", "*KEYWORD\r\n*PART\r\nbody\r\n1,1,1\r\n*PART\r\nbracket\r\n"
                                          "2,1,99      \r\n*END\r\n")
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    parts = work / "car" / "inc" / "parts.k"
    before = parts.read_bytes()
    ctx2, asked = session(config, work, "S2", request="Apply correction from check run #1", answers=[True])
    out = call(ctx2, "apply_check_correction", {"run": "1"})
    assert "Edited " in out and "field-level edit: only columns 5-6" in out, out
    after = parts.read_bytes()
    assert after == before.replace(b"2,1,99      \r\n", b"2,1,1      \r\n")  # every other byte identical
    assert [a.tool for a in asked] == ["file_edit"]
    note = asked[0].note
    assert "- 2,1,99" in note and "+ 2,1,1" in note
    assert "- *END" not in note and "+ *END" not in note and "  *END" in note  # D2: next line is context
    from champion.tools.changes import undo
    undo(ctx2, 1)
    assert parts.read_bytes() == before


def test_a_proposal_that_rewrites_the_layout_is_blocked_before_the_prompt(tmp_path, monkeypatch):
    script = history.SCRIPT.replace('"new": p["text"].replace(f",{p[\'mid\']}", f",{fallback}", 1)',
                                    '"new": p["text"].replace(f",{p[\'mid\']}", f", {fallback}", 1)')
    assert script != history.SCRIPT
    monkeypatch.setattr(history, "SCRIPT", script)
    config, work = make(tmp_path)
    ctx, _ = session(config, work, "S1")
    check(ctx, work)
    parts = work / "car" / "inc" / "parts.k"
    before = sha(parts)
    ctx2, asked = session(config, work, "S2", answers=[True])
    out = call(ctx2, "apply_check_correction", {"run": "1"})
    assert out.startswith("BLOCKED") and "more than its field values" in out, out
    assert asked == [] and sha(parts) == before
