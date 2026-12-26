"""T1.5a-MC-W P5 (F3, F6): a too-large max_chars is clamped to the limit (with a note) instead of refused, so the
model does not retry; approval waiting is measured separately from tool run time."""

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent / "pydyna"))

from champion.chat import format_event  # noqa: E402
from champion.core.hooks import ToolEvent, ToolEventRecorder  # noqa: E402
from champion.tools.filesystem import read_text_file  # noqa: E402
from test_t15a_mc_v_contract_coverage import make, run  # noqa: E402


def test_max_chars_above_the_limit_is_clamped_with_a_note(tmp_path):
    ctx, work = make(tmp_path, memory=False)
    cap = ctx.config.get("execution.max_output_chars")
    (work / "notes.txt").write_text("x" * (cap + 100))
    text = read_text_file(ctx, str(work / "notes.txt"), max_chars=cap * 4)
    assert f"max_chars {cap * 4} is above the limit of {cap}; {cap} used" in text
    assert text.split("\n", 2)[2] == "x" * cap


def test_the_approval_wait_is_counted_apart_from_the_run(tmp_path):
    ctx, work = make(tmp_path, memory=False)

    def slow_yes(request):
        time.sleep(0.4)
        return True
    ctx.approver = slow_yes
    out = run(ctx, work)
    assert "Run: PASSED" in out or "part-material-defined" in out, out
    assert ctx.approval_seconds >= 0.4


def test_the_event_line_shows_the_approval_wait_apart():
    recorder = ToolEventRecorder()
    inner = SimpleNamespace(approval_seconds=0.0)
    call = SimpleNamespace(tool_call_id="c1", tool_arguments="{}", context=inner)
    agent, tool = SimpleNamespace(name="champion"), SimpleNamespace(name="run_model_script")
    asyncio.run(recorder.on_tool_start(call, agent, tool))
    inner.approval_seconds += 12.5
    asyncio.run(recorder.on_tool_end(call, agent, tool, "done"))
    event = recorder.events[-1]
    assert event.approval_seconds == 12.5 and event.seconds < 1.0
    line = format_event(event, "champion")
    assert "waiting for approval 12.5 s" in line, line
