"""T1.5a-MC-W F9/F10 R5 (Linux, 1 Jan 2027, e0300f9, memory.enabled: true): the 7th message failed before any model
with Bedrock "The number of toolResult blocks at messages.10.content exceeds the number of toolUse blocks of
previous turn". Cause: the M6 session callback returned a shortened COPY of an older tool output; the Agents SDK
(0.24-0.30 prepare_input_with_session) keeps only history items it recognises (identity, then content) and stores
every other returned item as new input, so the copy was stored again, without its tool call, before the next user
message. These tests replay that conversation and check every request the orchestrator model gets, as Bedrock
Converse sees it, and the stored session.
"""

import asyncio
import dataclasses
import json
import re

import pytest
import yaml
from agents.models.chatcmpl_converter import Converter
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.bedrock import to_converse
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.memory.working import WorkingSettings, make_session_callback, select_history
from champion.policy.access import Folder
from champion.specialists import linux, pydyna
from champion.storage.audit import AuditLog
from champion.tools.changes import undo
from test_m3_scripts import SANDBOX
from test_mcw_f9_f10_include_paths import DECK, NAMES, deck_text, localized

BIG = 4660  # chars of the R5 compare answer of PyDyna (answer #13 of the Linux run)


def make(tmp_path, memory):
    work = (tmp_path / "work").resolve()
    work.mkdir(parents=True, exist_ok=True)
    data = {"llm": {"model_id": "m"},
            "execution": {"working_directory": str(work), "scripts": {"sandbox": SANDBOX, "review": False}},
            "memory": {"enabled": memory, "user_root": str(tmp_path / "mem")}}
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "config.yaml").write_text(yaml.safe_dump(data))
    return load_config(tmp_path / "config" / "config.yaml", env={}, cwd=tmp_path), work


def runtime(tmp_path, memory, top, members_out, answers):
    config, work = make(tmp_path, memory)
    remote = tmp_path / "cae" / "Material_Files"
    remote.mkdir(parents=True)
    for name in NAMES:
        (remote / name).write_text(f"*KEYWORD\n$ remote {name}\n*END\n")
        (work / name).write_text(f"*KEYWORD\n$ local {name}\n*END\n")
    data = deck_text(str(remote)).encode("latin-1")
    (work / DECK).write_bytes(data)
    (work / "OTHER_DECK.k").write_text("*KEYWORD\n*END\n")
    members = {}

    def models(spec, parent):
        members.setdefault(spec.name, FakeModel(list(members_out.get(spec.name, [text("ok")] * 20))))
        return members[spec.name]
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), level="1.2",
                         agent_factory=lambda model: orch.build_orchestrator(
                             model, [pydyna.PYDYNA, linux.LINUX], config, models=models))
    assert (rt.memory is not None) == memory
    rt.context.level = dataclasses.replace(rt.context.level, folders=(Folder(remote.resolve(), "read"),))
    asked, queue = [], list(answers)

    def approver(request):
        asked.append(request)
        return queue.pop(0) if request.tool == "file_edit" else True
    rt.context.approver = approver
    return rt, work, remote, data, members, asked


def converse_problems(items) -> list[str]:
    """Bedrock Converse rules: the toolResult blocks of a user message answer exactly the toolUse blocks of the
    assistant message just before it; every toolUse is answered there."""
    _, turns = to_converse(Converter.items_to_messages(list(items)))
    problems, uses = [], []
    for index, turn in enumerate(turns):
        ids = [b["toolResult"]["toolUseId"] for b in turn["content"] if "toolResult" in b]
        if turn["role"] == "user":
            if sorted(ids) != sorted(uses) and (ids or uses):
                problems.append(f"messages.{index}: toolResult {ids} for toolUse {uses}")
            uses = []
        else:
            uses = [b["toolUse"]["toolUseId"] for b in turn["content"] if "toolUse" in b]
    return problems


def session_problems(items) -> list[str]:
    """Stored history: each call once, each output once and after its own call (a user may repeat a message, so
    equal user or answer texts are allowed)."""
    problems, open_calls, seen_out = [], set(), set()
    for item in items:
        kind = item.get("type")
        if kind == "function_call":
            if item["call_id"] in open_calls:
                problems.append(f"repeated call {item['call_id']}")
            open_calls.add(item["call_id"])
        elif kind == "function_call_output":
            if item["call_id"] not in open_calls or item["call_id"] in seen_out:
                problems.append(f"orphan or repeated output {item['call_id']}")
            seen_out.add(item["call_id"])
    return problems


R5_MESSAGES = [f"compare {DECK} and OTHER_DECK.k", "Edit that file and remove the path.",
               "list the include files of OTHER_DECK.k", "list the include files of OTHER_DECK.k",
               f"list the include files of {DECK}", "Edit that file and remove the path.",
               "Edit that file and remove the path."]


def r5_scripts():
    top = FakeModel([tool_call("pydyna_agent", {"input": "compare the two files"}, "tooluse_o1"),
                     text("compared"),
                     tool_call("pydyna_agent", {"input": "remove the include folders"}, "tooluse_o2"),  # -> n
                     tool_call("pydyna_agent", {"input": "remove the include folders"}, "tooluse_o3"),  # -> y
                     text("done")])
    members = {"pydyna": [tool_call("pydyna_model_agent", {"input": "compare"}, "tooluse_p1"), text("c" * BIG),
                          text("listed"), text("listed"), text("listed"),
                          tool_call("pydyna_model_agent", {"input": "localize"}, "tooluse_p2"),
                          tool_call("pydyna_model_agent", {"input": "localize"}, "tooluse_p3"), text("changed")],
               "pydyna_model": [tool_call("model_files", {"path": DECK}, "tooluse_m1"), text("m" * BIG),
                                tool_call("localize_includes", {"path": DECK}, "tooluse_m2"),
                                tool_call("localize_includes", {"path": DECK}, "tooluse_m3"), text("changed")]}
    return top, members


@pytest.mark.parametrize("memory", [True, False])
def test_the_r5_conversation_sends_paired_tool_results_and_stores_nothing_twice(tmp_path, memory):
    top, members_out = r5_scripts()
    rt, work, remote, data, members, asked = runtime(tmp_path, memory, top, members_out, answers=[False, True])
    turns = []
    for message in R5_MESSAGES:
        turns.append(asyncio.run(rt.ask(message)))
        stored = asyncio.run(rt.session.get_items())
        assert session_problems(stored) == [], (message, session_problems(stored))
        assert len([i for i in stored if i.get("role") == "user"]) == len(turns)      # one user item per message
    for number, call in enumerate(top.calls):
        assert converse_problems(call["input"]) == [], (number, converse_problems(call["input"]))
    assert "Which model file do you mean?" in turns[1].text                        # R3 still asks
    assert "nothing was run or changed" in turns[5].text                           # R4: n
    assert (work / DECK).read_bytes() == localized(data, remote)                   # R5: y applied
    assert "overall status: PASSED - change #" in turns[6].text
    assert len([a for a in asked if a.tool == "file_edit"]) == 2
    stored = asyncio.run(rt.session.get_items())
    full = next(i for i in stored if i.get("call_id") == "tooluse_o1" and i.get("type") == "function_call_output")
    assert len(full["output"]) > BIG                                    # the session keeps the whole result
    last = top.calls[-2]["input"]                                       # the request of message 7 (y)
    sent = next(i for i in last if i.get("call_id") == "tooluse_o1" and i.get("type") == "function_call_output")
    if memory:
        assert sent["output"].endswith("call the tool again for the full text)") and len(sent["output"]) < 2200
    else:
        assert sent["output"] == full["output"]

    def plain(item):  # what may differ between the stored and the sent history: only an older output's length
        return {**item, "output": ""} if item.get("type") == "function_call_output" else item
    earlier = [plain(i) for i in last[:len(stored) - 3]]               # history part of that request
    assert earlier == [plain(i) for i in stored[:len(earlier)]]        # same items, ids, order and user words


@pytest.mark.parametrize("memory", [True, False])
def test_consecutive_turns_with_several_large_tool_calls_keep_pairs_and_the_user_words(tmp_path, memory):
    script = []
    for n in range(6):  # two specialist calls in one answer, each with a large result; Bedrock-like ids
        script += [[*tool_call("pydyna_agent", {"input": f"part {n} a"}, f"tooluse_{n}a"),
                    *tool_call("linux_coder_agent", {"input": f"part {n} b"}, f"tooluse_{n}b")],
                   text(f"answer {n}")]
    top = FakeModel(script)
    big = {"pydyna": [text("p" * BIG)] * 6, "linux_coder": [text("l" * BIG)] * 6}
    rt, work, remote, data, members, asked = runtime(tmp_path, memory, top, big, answers=[])
    words = [f"question {n}: explain the two parts of this task in detail" for n in range(6)]
    for message in words:
        asyncio.run(rt.ask(message))
    stored = asyncio.run(rt.session.get_items())
    assert session_problems(stored) == []
    assert len([i for i in stored if i.get("type") == "function_call_output"]) == 12   # 2 per turn, once each
    for call in top.calls:
        assert converse_problems(call["input"]) == []
        users = [i["content"] for i in call["input"] if i.get("role") == "user"]
        assert all(any(u.startswith(w) or w in u for w in words) for u in users if isinstance(u, str))


# ----------------------------------------------------------------- the callback itself
def turn(n, output):
    return [{"role": "user", "content": f"q{n}"},
            {"type": "function_call", "call_id": f"c{n}", "name": "t", "arguments": "{}"},
            {"type": "function_call_output", "call_id": f"c{n}", "output": output},
            {"role": "assistant", "content": f"a{n}"}]


def test_the_callback_returns_the_history_objects_it_got_with_only_older_outputs_shortened():
    history = [item for n in range(5) for item in turn(n, "o" * 5000)]
    before = json.loads(json.dumps(history))
    seen = []
    result = make_session_callback(WorkingSettings(), on_dropped=seen.append)(history, [{"role": "user",
                                                                                        "content": "new"}])
    ids = {id(item) for item in history}
    assert all(id(item) in ids for item in result[:-1])                 # history objects: not stored again
    outputs = [i["output"] for i in result if i.get("type") == "function_call_output"]
    assert [len(o) < 5000 for o in outputs] == [True, True, True, False, False]       # last 2 turns in full
    shaped = [{**i, "output": ""} if i.get("type") == "function_call_output" else i for i in result[:-1]]
    assert shaped == [{**i, "output": ""} if i.get("type") == "function_call_output" else i for i in before]
    assert [i.get("call_id") for i in result[:-1]] == [i.get("call_id") for i in before]   # ids and order


def test_select_history_itself_still_never_changes_its_input():
    history = [item for n in range(5) for item in turn(n, "o" * 5000)]
    before = json.loads(json.dumps(history))
    select_history(history, [], WorkingSettings())
    assert history == before


def test_turns_dropped_for_the_budget_reach_the_summary_whole():
    history = [item for n in range(5) for item in turn(n, "o" * 5000)]
    seen = []
    result = make_session_callback(WorkingSettings(max_tokens=3000), on_dropped=seen.append)(
        history, [{"role": "user", "content": "new"}])
    dropped = [item for turns in seen for group in turns for item in group]
    assert dropped and all(len(i["output"]) == 5000 for i in dropped if i.get("type") == "function_call_output")
    assert converse_problems(result) == [] and [i["role"] for i in result if i.get("role")][-1] == "user"


def run_r5(tmp_path, memory):
    top, members_out = r5_scripts()
    rt, work, remote, data, members, asked = runtime(tmp_path, memory, top, members_out, answers=[False, True])
    snapshots = []
    for message in R5_MESSAGES:
        asyncio.run(rt.ask(message))
        snapshots.append((rt.audit.recent(limit=1000), rt.audit.answers(), asyncio.run(rt.session.get_items())))
    return rt, snapshots, work, remote, data


def stable(rows, root):  # rows without times, random ids and the test folder
    drop = {"ts", "task_id", "session_id", "duration_ms", "elapsed_ms"}
    return [json.loads(re.sub(r"route-[0-9a-f]{32}", "route-*", json.dumps(
        {k: v for k, v in sorted(row.items()) if k not in drop}, default=str).replace(str(root), "<T>")))
        for row in rows]


def test_compaction_changes_no_stored_conversation_and_no_audit_record(tmp_path):
    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    on, on_snaps, work, remote, data = run_r5(tmp_path / "on", True)
    off, off_snaps, *_ = run_r5(tmp_path / "off", False)
    sources = {p.name: p.read_bytes() for p in remote.iterdir()}
    for (events, answers, items), (events_off, answers_off, items_off) in zip(on_snaps, off_snaps):
        assert stable(items, tmp_path / "on") == stable(items_off, tmp_path / "off")                   # stored conversation: identical to memory off
        assert [(e["tool"], e["decision"]) for e in events] == [(e["tool"], e["decision"]) for e in events_off]
        assert [a["route"] for a in answers] == [a["route"] for a in answers_off]
    for earlier, later in zip(on_snaps, on_snaps[1:]):              # earlier records never rewritten later
        assert later[0][:len(earlier[0])] == earlier[0]             # tool events: only appended
        assert later[1][:len(earlier[1])] == earlier[1]             # answer records: only appended
        assert later[2][:len(earlier[2])] == earlier[2]             # the session only grows; old items unchanged
    changes = on.audit.session_changes()
    assert len(changes) == 1 and changes[0]["action"] == "modified"            # the one approved change (y)
    assert "restored" in undo(on.context, 1) and (work / DECK).read_bytes() == data   # byte-identical again
    assert {p.name: p.read_bytes() for p in remote.iterdir()} == sources       # source include files untouched
