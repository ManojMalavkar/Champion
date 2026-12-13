"""CR-24.11 / CR-24.12: defects confirmed by the AM5 round-3 evidence (Linux 13 Dec 2026).

* C7: *MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE reported without _TITLE; fixed-width MIDs read from stripped lines.
* parts.k (included twice, second entry "already listed") reported under files_not_read although it was read.
* C8: the terminal capture lost part of the final answer - Champion now records the delivered answer itself.
* C10: identical invalid file_edit calls got the SDK's bare error (no reason, no audit row, no repeat stop);
  the confirmed turn previewed the same files again.
"""

import asyncio
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

from agents import RunConfig
from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.core.requests import begin_turn, confirmation_note
from champion.specialists.pydyna import MODEL
from champion.specialists.pydyna.keyword_text import base_keyword, field, keyword_blocks
from champion.specialists.pydyna.model_files import preview
from champion.specialists.pydyna.model_run import HELPER_FILE, TREE_FILE
from champion.storage.audit import AuditLog
from test_m3_scripts import runs
from test_t15a_m0_model_run import call, setup

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acceptance"))

RESULT = ("json.dump({'schema_version': '1.0', 'script_id': 's', 'status': 'success', 'inputs': {'model': "
          "tree['root']}, 'method': 'm', 'results': RESULTS, 'verification': {'execution_passed': True, "
          "'engineering_verified': False}}, open('result.json', 'w'))\n")


def script(body: str) -> str:
    return "import json\ntree = json.load(open('model_files.json'))\n" + body + RESULT


HELPER_SCRIPT = script(
    "from champion_keywords import keyword_blocks, field\n"
    "materials = []\n"
    "for path in tree['read']:\n"
    "    for block in keyword_blocks(path):\n"
    "        if block['keyword'].upper().startswith('MAT') and block['cards']:\n"
    "            materials.append({'mid': int(field(block['cards'][0][1], 0)), 'keyword': block['keyword'],\n"
    "                              'base_keyword': block['base'], 'file': path, 'line': block['line']})\n"
    "RESULTS = {'materials': materials, 'files_not_read': tree['not_read']}\n")


# --- C7: the optional helper ---------------------------------------------------------------------------------

def test_helper_keeps_keywords_exact_and_reads_fields_from_the_original_line(tmp_path):
    deck = tmp_path / "d.k"
    deck.write_text("*KEYWORD\n$ comment\n*MAT_ELASTIC\n$      mid        ro\n         1   7.85e-9  210000.0\n"
                    "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE\nsteel DP600\n2,7.85e-9,210000.,0.3\n*MAT_RIGID_TITLE\n")
    blocks = list(keyword_blocks(str(deck)))
    assert [b["keyword"] for b in blocks] == ["KEYWORD", "MAT_ELASTIC", "MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE",
                                              "MAT_RIGID_TITLE"]
    standard, titled, empty = blocks[1], blocks[2], blocks[3]
    assert standard["base"] == "MAT_ELASTIC" and standard["title"] is None and standard["line"] == 3
    assert standard["cards"] == [(5, "         1   7.85e-9  210000.0")]       # the original line, not stripped
    raw = standard["cards"][0][1]
    assert field(raw, 0) == "1" and field(raw, 1) == "7.85e-9" and field(raw, 2) == "210000.0"
    assert field(raw.strip(), 0) != "1"                                    # round 3: a stripped line moves columns
    assert titled["base"] == "MAT_PIECEWISE_LINEAR_PLASTICITY" and titled["title"] == "steel DP600"
    assert titled["cards"] == [(8, "2,7.85e-9,210000.,0.3")] and field(titled["cards"][0][1], 0) == "2"
    assert "_title_pending" not in empty and empty["cards"] == [] and empty["title"] is None
    assert base_keyword("MAT_024") == "MAT_024"


def test_run_folder_gets_the_helper_and_explicit_read_lists(tmp_path):
    ctx, work, model, secret, expected, _ = setup(tmp_path, script=HELPER_SCRIPT)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "Run: PASSED" in out and "result.json: valid (contract 1.0)" in out, out
    run = runs(work)[-1]
    assert (run / HELPER_FILE).is_file()
    tree = json.loads((run / TREE_FILE).read_text())
    parts = str(model / "parts.k")
    assert parts in tree["read"] and parts in tree["repeated"]                # repeated include: read once
    assert {e["file"] for e in tree["not_read"]} == {"missing_file.k", str(secret / "hidden.k")}
    result = json.loads((run / "result.json").read_text())["results"]
    found = {m["mid"]: ("*" + m["keyword"], str(Path(m["file"]).relative_to(model))) for m in result["materials"]}
    assert found == expected                                              # _TITLE kept, MIDs from raw lines
    assert "Source check: 6 record(s) with a keyword card match the deck lines exactly" in out
    assert all(not str(e["file"]).endswith("parts.k") for e in result["files_not_read"])


def test_a_keyword_without_its_title_option_fails_the_source_check(tmp_path):
    stripped = HELPER_SCRIPT.replace("'keyword': block['keyword']", "'keyword': block['base']")
    ctx, work, model, *_ = setup(tmp_path, script=stripped)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "result.json: INVALID" in out and "Run: FAILED" in out, out
    assert ("record keyword 'MAT_PIECEWISE_LINEAR_PLASTICITY' at mats.k:2 differs from the deck, which has "
            "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE") in out


def test_a_wrong_keyword_line_fails_and_other_results_are_not_checked(tmp_path):
    wrong = HELPER_SCRIPT.replace("'line': block['line']", "'line': block['line'] + 1")
    ctx, work, model, *_ = setup(tmp_path, script=wrong)
    assert "is not a keyword line" in call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    # no file/line pair: not a claim about a source keyword card, so not checked (e.g. counts, summaries)
    summary = script("RESULTS = {'by_keyword': [{'keyword': 'MAT_ANYTHING', 'count': 2}], 'files_not_read': []}\n")
    ctx, work, model, *_ = setup(tmp_path / "b", script=summary)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "result.json: valid" in out and "Source check" not in out, out


# --- read status: a repeated include is read ------------------------------------------------------------------

def test_a_repeated_include_reported_as_not_read_fails(tmp_path):
    # the round-3 script: every entry whose status is not "ok" went to files_not_read (parts.k: already listed)
    bad = HELPER_SCRIPT.replace("'files_not_read': tree['not_read']",
                                "'files_not_read': [{'file': e['path'], 'status': e['status']} for e in "
                                "tree['files'] if e['status'] != 'ok']")
    ctx, work, model, *_ = setup(tmp_path, script=bad)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "result.json: INVALID" in out and f"files_not_read lists '{model / 'parts.k'}'" in out, out
    assert "the script read it (Champion's read log)" in out
    # missing / unauthorized entries (not bound) are fine to list
    assert "missing_file.k" not in out.split("files_not_read lists")[1].split(";")[0]


# --- C10: invalid arguments, repeated previews -----------------------------------------------------------------

def _edit(ctx, raw):
    from champion.tools.guard import tool_error_formatter

    tool = next(t for t in MODEL.tools if getattr(t, "name", "") == "file_edit")
    tc = ToolContext(ctx, usage=Usage(), tool_name="file_edit", tool_call_id="t", tool_arguments=raw)
    tc.run_config, tc.agent = RunConfig(tool_error_formatter=tool_error_formatter), MODEL
    return str(asyncio.run(tool.on_invoke_tool(tc, raw)))


def test_identical_invalid_tool_calls_get_the_reason_an_audit_row_and_a_stop(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    begin_turn(ctx, "repair the script")
    path = work / "model_a.py"
    path.write_text("x = 1\nf0 = first_field(s)\n")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    bad = json.dumps({"path": str(path), "edits": [{"old_text": "f0 = first_field(s)", "new_text": "f0 = 2"}],
                      "expected_sha256": sha})
    first = _edit(ctx, bad)
    assert first.startswith("ERROR: the arguments do not match file_edit's parameters: edits.0.operation: missing")
    assert "f0 = 2" not in first                                           # field names only, not the values
    assert "Nothing was run or changed" in first and path.read_text().endswith("first_field(s)\n")
    rows = [r for r in ctx.audit.recent(20) if r["tool"] == "file_edit"]
    assert rows and rows[-1]["decision"] == "error" and "do not match" in rows[-1]["reason"]
    assert _edit(ctx, bad).startswith("STOPPED: this exact file_edit call failed before") and not ctx.turn_stop
    assert _edit(ctx, bad).startswith("STOPPED") and "file_edit was called 3 times" in ctx.turn_stop
    # a changed call is a new call: the valid retry runs
    ctx.turn_stop = ""
    good = json.dumps({"path": str(path), "edits": [{"operation": "replace", "old_text": "f0 = first_field(s)",
                                                     "new_text": "f0 = 2"}], "expected_sha256": sha})
    assert not _edit(ctx, good).startswith(("ERROR", "STOPPED")) and path.read_text().endswith("f0 = 2\n")


def test_previews_are_kept_for_the_task_across_the_confirmation(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    begin_turn(ctx, "Extract all materials from main.k")
    first = preview(ctx, str(model / "sub" / "mats.k"), "*MAT", 20)
    begin_turn(ctx, "yes")                                                   # a confirmation: the same task
    note = confirmation_note(ctx)
    assert "Already previewed in this task" in note and "mats.k (*MAT, 20 lines)" in note
    again = preview(ctx, str(model / "sub" / "mats.k"), "*MAT", 20)
    assert again.startswith("[Champion: the same preview was already given in this task") and again.endswith(first)
    other = preview(ctx, str(model / "sub" / "mats.k"), "*MAT_RIGID", 20)  # other arguments: a new preview
    assert not other.startswith("[Champion")
    (model / "sub" / "mats.k").write_text((model / "sub" / "mats.k").read_text() + "$ changed\n")
    assert not preview(ctx, str(model / "sub" / "mats.k"), "*MAT", 20).startswith("[Champion")  # file changed
    begin_turn(ctx, "List the parts of main.k")                              # a new task: nothing kept
    assert not preview(ctx, str(model / "sub" / "mats.k"), "*MAT", 20).startswith("[Champion")


def test_model_instructions_name_the_rules():
    text = MODEL.instructions if isinstance(MODEL.instructions, str) else ""
    assert "ORIGINAL line, never from a stripped one" in text and "champion_keywords.py" in text
    assert "EXACTLY as written in the deck" in text and "\"not_read\"" in text and "NOT unread" in text


# --- C8 / CR-24.11: the delivered answer is recorded ----------------------------------------------------------

def test_the_delivered_answer_is_recorded_exactly_and_exported(tmp_path):
    from champion.chat import answer
    from champion.core.runtime import TurnResult, TurnUsage, record_answer
    from am5 import export_answers

    db = tmp_path / "champion.db"
    ctx, work, model, *_ = setup(tmp_path)
    ctx.audit = AuditLog(db)
    assert oct(os.stat(db).st_mode & 0o777) == "0o600"
    begin_turn(ctx, "Extract all materials")
    begin_turn(ctx, "yes")
    ctx.turn_run_folders = ["20261213-073405-model_extract_materials-8e61ed61"]
    text = ("PyDyna/Model answered:\n\nNOT READ [not authorized]: x (... /access outside read)\n"
            "The results above do not include the content of these files: they are INCOMPLETE.\n"
            "Engineering correctness: not verified")

    class Runtime:  # the chat prints what runtime.ask returns
        context = ctx
        max_turns = 5

        async def ask(self, words, on_tool_event=None):
            return record_answer(ctx, TurnResult(text=text, usage=TurnUsage(10, 5, 5, 153218), verbatim=True),
                                 "routed")

    shown = []
    assert asyncio.run(answer(Runtime(), "yes", shown.append))
    row = ctx.audit.answers()[-1]
    assert row["text"] == text and text in shown                            # what the interface got, exactly
    assert row["sha256"] == hashlib.sha256("\n".join([text]).encode()).hexdigest()
    assert f"  [153218 tokens, 10 model call(s)] Answer record: #{row['id']}, SHA-256 {row['sha256'][:16]}" in shown
    assert row["turn"] == 2 and row["task_id"] == ctx.task_id and row["route"] == "routed"
    assert json.loads(row["run_folders"]) == ctx.turn_run_folders and row["tokens"] == 153218
    assert row["model_calls"] == 10 and row["redacted"] == 0 and row["cut"] == 0
    out = tmp_path / "evidence"
    out.mkdir()
    from datetime import datetime, timezone
    lines = export_answers(db, datetime(2000, 1, 1, tzinfo=timezone.utc), out)
    assert (out / "final_answer_01.txt").read_bytes() == text.encode() and "SHA-256 matches" in "\n".join(lines)


def test_answer_record_redacts_credentials_and_keeps_the_retention(tmp_path):
    from champion.core.runtime import TurnResult, record_answer

    db = tmp_path / "champion.db"
    ctx, *_ = setup(tmp_path)
    ctx.audit = AuditLog(db)
    begin_turn(ctx, "q")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO answers (session_id, ts, task_id, turn, route, user_request, text, sha256, chars, "
                "redacted, cut, run_folders, tokens, model_calls) VALUES ('old', '2020-01-01T00:00:00.000+00:00', "
                "'t', 1, 'direct', '', 'old answer', 'x', 10, 0, 0, '[]', 0, 0)")
    con.commit()
    secret = "token dapi" + "0123456789abcdef" * 2
    turn = record_answer(ctx, TurnResult(text=f"answer with {secret}"), "direct")
    rows = ctx.audit.answers(this_session=False)
    assert [r["text"] for r in rows] == ["answer with token [token hidden by Champion]"]   # old row deleted
    assert rows[0]["redacted"] == 1 and rows[0]["sha256"] == turn.answer_sha256
    ctx.config.data["storage"]["record_answers"] = False                    # off: nothing stored, nothing shown
    assert record_answer(ctx, TurnResult(text="x"), "direct").answer_id is None
