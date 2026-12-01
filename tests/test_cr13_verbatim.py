"""CR-13: structured verbatim relay - a single sub-agent answer reaches the user byte for byte.

Linux run 29 Nov 2026 (c95c71c): CR-12 passed the Keyword answer through PyDyna unchanged, but
Champion's final reply still rewrote it ("not in the data" -> "-" with a false note, a source per
field, alias dropped). The mode is a structured field of the specialist result, never read from text.
"""

import asyncio

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.specialists.base import SpecialistSpec
from champion.storage.audit import AuditLog

USER = "Show the fields of *MAT_024 with their units and source."
TABLE = ("Keyword: *MAT_024\n"
         "Aliases: *MAT_PIECEWISE_LINEAR_PLASTICITY\n"
         "Sources (whole record): PyDyna codegen schema; curated reference\n"
         "\n"
         "| Field | Unit | Meaning |\n"
         "| --- | --- | --- |\n"
         "| MID | not in the data | Material identification |\n"
         "| RO | tonne/mm^3 | Mass density |\n"
         "| E | MPa | Young's modulus |\n"
         "| ETAN | not in the data | Tangent modulus  |\n"
         "| ES1-ES8 | not in the data | Yield stress \u2013 each |\n"
         "\t \n")
REWRITE = "| ETAN | - | Curated reference |  (official LS-DYNA documentation assigns no unit)"
HEADER = "PyDyna/Keyword answered (shown exactly as returned; Champion did not rewrite it):"

MEMBER = SpecialistSpec(name="cr13_member", title="Keyword", description="Keywords.", instructions="Look up.")
OTHER = SpecialistSpec(name="cr13_other", title="Code", description="Code.", instructions="Code.")
GROUP = SpecialistSpec(name="cr13_group", title="PyDyna", description="PyDyna.", instructions="Lead.",
                       members=(MEMBER, OTHER))
SOLO = SpecialistSpec(name="cr13_solo", title="Solo", description="Solo.", instructions="Answer.")


class HookModel(FakeModel):
    """FakeModel that runs a hook before answering (a file change or a "no" during the turn)."""

    def __init__(self, outputs, hook):
        super().__init__(outputs)
        self.hook = hook

    async def get_response(self, *args, **kwargs):
        self.hook()
        return await super().get_response(*args, **kwargs)


@pytest.fixture
def config(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n")
    return load_config(tmp_path / "cfg" / "config.yaml", env={}, cwd=tmp_path)


def ask(config, top, specs, models):
    rt = ChampionRuntime(config, model=top, audit=AuditLog(), agent_factory=lambda model: orch.build_orchestrator(
        model, specs, config, models=lambda spec, parent: models.get(spec.name) or FakeModel([])))
    turn = asyncio.run(rt.ask(USER))
    return rt, turn.text


def keyword_turn(config, member_model):
    top = FakeModel([tool_call("cr13_group_agent", {"input": USER}), text(REWRITE)])
    group = FakeModel([tool_call("cr13_member_agent", {"input": "*MAT_024"}), text("group rewrite")])
    return ask(config, top, [GROUP], {"cr13_group": group, "cr13_member": member_model})


def test_a_single_verbatim_answer_reaches_the_user_byte_for_byte(config):
    rt, reply = keyword_turn(config, FakeModel([text(TABLE)]))
    assert reply == f"{HEADER}\n{TABLE}"
    body = reply.split("\n", 1)[1]
    assert body.encode("utf-8") == TABLE.encode("utf-8")  # byte for byte, also the trailing whitespace
    assert body.count("not in the data") == 3
    assert "Sources (whole record): PyDyna codegen schema; curated reference" in body
    assert "Aliases: *MAT_PIECEWISE_LINEAR_PLASTICITY" in body
    assert "| --- | --- | --- |" in body
    fields = [line.split("|")[1].strip() for line in body.splitlines() if line.startswith("| ") and "---" not in line]
    assert fields == ["Field", "MID", "RO", "E", "ETAN", "ES1-ES8"]  # the order kept
    assert REWRITE not in reply and "group rewrite" not in reply and "passed on unchanged" not in reply
    (entry,) = rt.context.turn_results
    assert entry["response_mode"] == orch.VERBATIM and entry["agent"] == "PyDyna/Keyword"


def test_the_marker_text_alone_does_not_make_an_answer_verbatim(config):
    marked = f"{TABLE}\n\n[PyDyna/Keyword's answer, passed on unchanged by PyDyna]"
    top = FakeModel([tool_call("cr13_solo_agent", {"input": USER}), text("Champion's own reply")])
    rt, reply = ask(config, top, [SOLO], {"cr13_solo": FakeModel([text(marked)])})
    assert reply == "Champion's own reply"
    assert rt.context.turn_results[0]["response_mode"] == orch.SYNTHESIS


def test_two_specialists_use_champions_synthesis(config):
    top = FakeModel([tool_call("cr13_group_agent", {"input": USER}, "c1") + tool_call("cr13_solo_agent", {"input": "x"}, "c2"),
                     text("combined by Champion")])
    group = FakeModel([tool_call("cr13_member_agent", {"input": "*MAT_024"}), text("g")])
    _, reply = ask(config, top, [GROUP, SOLO], {"cr13_group": group, "cr13_member": FakeModel([text(TABLE)]),
                                                "cr13_solo": FakeModel([text("solo")])})
    assert reply == "combined by Champion"


def test_a_group_with_two_sub_agent_answers_uses_champions_synthesis(config):
    top = FakeModel([tool_call("cr13_group_agent", {"input": USER}), text("combined by Champion")])
    group = FakeModel([tool_call("cr13_member_agent", {"input": "a"}, "c1") + tool_call("cr13_other_agent", {"input": "b"}, "c2"),
                       text("group combined")])
    _, reply = ask(config, top, [GROUP], {"cr13_group": group, "cr13_member": FakeModel([text(TABLE)]),
                                          "cr13_other": FakeModel([text("code")])})
    assert reply == "combined by Champion"


@pytest.mark.parametrize("case", ["changed a file", "user said no"])
def test_an_action_warning_uses_champions_synthesis(config, case):
    holder = {}

    def hook():
        rt = holder.get("rt")
        if rt is None:
            return
        if case == "changed a file":
            rt.audit.change_count = lambda: 1
        else:
            rt.context.declined.add("fingerprint")

    original = ChampionRuntime.__init__

    def init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.audit.change_count = lambda: 0
        holder["rt"] = self

    ChampionRuntime.__init__ = init
    try:
        _, reply = keyword_turn(config, HookModel([text(TABLE)], hook))
    finally:
        ChampionRuntime.__init__ = original
    assert not reply.startswith(HEADER) and TABLE not in reply
    # Champion's own reply: its synthesis, or after a "no" the decline notice (the turn stops there)
    assert reply == (REWRITE if case == "changed a file" else orch.DECLINED_ANSWER)


def test_an_error_or_block_from_the_sub_agent_uses_champions_synthesis(config):
    _, reply = keyword_turn(config, FakeModel([text("BLOCKED: lookup_keyword is not allowed at level 1.0")]))
    assert reply == REWRITE


def test_verbatim_reply_needs_exactly_one_call_with_the_structured_mode():
    class Ctx:
        declined, audit = set(), None
        turn_results = [{"tool": "g", "agent": "G/K", "response_mode": orch.VERBATIM, "content": "body "}]

    assert orch.verbatim_reply(Ctx, ["g"], 0) == "G/K answered (shown exactly as returned; Champion did not rewrite it):\nbody "
    assert orch.verbatim_reply(Ctx, ["session_info", "g"], 0) is None  # Champion also used its own tool
    assert orch.verbatim_reply(Ctx, ["other"], 0) is None
    Ctx.declined = {"fingerprint"}  # a "no" in this turn (second line of defence after the decline stop)
    assert orch.verbatim_reply(Ctx, ["g"], 0) is None
    Ctx.declined = set()
    Ctx.turn_results = [dict(Ctx.turn_results[0], response_mode=orch.SYNTHESIS)]
    assert orch.verbatim_reply(Ctx, ["g"], 0) is None
