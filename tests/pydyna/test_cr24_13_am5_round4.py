"""CR-24.13: two findings of the AM5 round-4 evidence (Linux 13 Dec 2026).

* files_not_read entries named the file under "path" / "name" - the read-status check only looked at "file".
* A run_model_script call took 67 s and returned 454 chars with no prompt and no run folder: the script reviewer
  refused it ("Not run: ..."), but the audit row said "allow" with no reason and the tool line showed only
  "454 chars" - the refusal was not diagnosable from the evidence.
"""

import asyncio
import json

from agents import RunContextWrapper

from champion.chat import format_event
from champion.core.hooks import ToolEvent
from champion.tools.guard import run_guarded
from test_cr24_12_am5_round3 import HELPER_SCRIPT
from test_t15a_m0_model_run import call, setup


def listing(entries: str) -> str:
    return HELPER_SCRIPT.replace("'files_not_read': tree['not_read']", f"'files_not_read': {entries}")


def run(tmp_path, entries):
    ctx, work, model, secret, *_ = setup(tmp_path, script=listing(entries))
    return call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"]), model, secret


def test_a_read_file_is_found_under_file_path_or_name(tmp_path):
    for n, entry in enumerate(["[{'path': str(tree['read'][2])}]",          # absolute, key "path"
                               "[{'name': 'parts.k', 'status': 'already listed'}]",  # relative, key "name"
                               "[str(tree['read'][2])]",                    # a bare string
                               "[{'file': None, 'path': 'sub/../parts.k'}]"]):  # normalised relative path
        out, model, _ = run(tmp_path / str(n), entry)
        assert "result.json: INVALID" in out and "files_not_read lists" in out, (entry, out)
        assert "but Champion bound it" in out


def test_champions_not_read_entries_pass_in_any_shape(tmp_path):
    # the round-4 shape: Champion's own entries copied whole, file named under "path" and "name"
    out, model, secret = run(tmp_path, "[{'path': e['file'], 'name': e['file'], 'status': e['status'], "
                                       "'included_by': tree['root'], 'line': 10} for e in tree['not_read']]")
    assert "result.json: valid" in out and "files_not_read lists" not in out, out
    # a relative name that is not a bound file (and ".." names) is not taken for one
    out, *_ = run(tmp_path / "b", "[{'name': 'other/unknown.k'}, {'path': '../restricted/x.k'}]")
    assert "result.json: valid" in out, out


def test_a_not_run_refusal_is_audited_as_a_block_with_its_reason(tmp_path):
    ctx, *_ = setup(tmp_path)
    refusal = ("Not run: the script reviewer refused model_x.py (SHA-256 b43cf2e6f27959ec...). Nothing was run.\n"
               "- it also checks *PART materials, which the request did not ask for")
    text = asyncio.run(run_guarded(RunContextWrapper(ctx), "run_model_script", {"path": "model_x.py"},
                                   lambda: refusal))
    assert text == refusal
    row = ctx.audit.recent(1)[-1]
    assert row["tool"] == "run_model_script" and row["decision"] == "block", row
    assert "script reviewer refused model_x.py" in row["reason"] and "did not ask for" in row["reason"]


def test_a_static_check_refusal_through_run_model_script(tmp_path):
    bad = "import subprocess\nsubprocess.run(['ls'])\n" + HELPER_SCRIPT
    ctx, work, model, *_ = setup(tmp_path, script=bad)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert out.startswith("Not run:"), out
    row = [r for r in ctx.audit.recent(10) if r["tool"] == "run_model_script"][-1]
    assert row["decision"] == "block" and row["reason"].startswith("Not run:"), row


def test_the_tool_line_shows_why_it_was_not_run():
    preview = ("Not run: the script reviewer refused model_x.py (SHA-256 b43cf2e6f27959ec...). Nothing was run.\n"
               "- reason")
    line = format_event(ToolEvent(phase="end", agent="PyDyna/Model", tool="run_model_script", arguments="",
                                  result_chars=454, seconds=66.72, result_preview=preview))
    assert "<- run_model_script: Not run: the script reviewer refused model_x.py" in line
    assert "454 chars in" not in line
