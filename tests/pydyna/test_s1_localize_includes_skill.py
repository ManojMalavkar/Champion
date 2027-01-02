"""S1 pilot lsdyna.localize_includes (user approval 1 Jan 2027): the skill is valid text only, the F9/F10 Model
instructions are kept, and in a full turn the Model agent loads the skill before localize_includes.

Both cases of the approved acceptance: all includes present (dry run, one approval, change, byte-identical undo)
and one include missing (BLOCKED, zero approval prompts, file unchanged). The F9/F10 tools are reused unchanged.
"""

import asyncio
import hashlib

import yaml
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.runtime import ChampionRuntime
from champion.skills import BUILTIN, check_text, load_all, load_text
from champion.specialists import linux, pydyna
from champion.specialists.pydyna import MODEL
from champion.storage.audit import AuditLog
from champion.tools.changes import undo
from test_mcw_f9_f10_include_paths import DECK, NAMES, localized, setup

SKILL = "lsdyna.localize_includes"
MISSING = "phase4_gissmo.key.asc"
F9_F10 = ("Include paths (F9/F10): when the user asks to remove the folders from a model file's *INCLUDE names because\n"
          "   the files are local now, call localize_includes(path) - it reads every *INCLUDE")
REQUEST = f"Edit {DECK} and remove the path."


def test_the_builtin_pilot_skill_is_valid_and_its_sha256_matches():
    code, report = check_text()
    assert code == 0 and f"OK   {SKILL} 0.1 (pilot)" in report, report
    skills, problems = load_all()
    assert problems == [] and list(skills) == [SKILL]
    meta = yaml.safe_load((BUILTIN / SKILL / "skill.yaml").read_text())
    assert meta["instructions_sha256"] == hashlib.sha256((BUILTIN / SKILL / "instructions.md").read_bytes()).hexdigest()
    assert meta["specialists"] == ["pydyna_model"] and meta["library_scripts"] == []
    assert set(meta["tools"]) <= set(MODEL.tool_names)


def test_the_skill_is_procedure_text_with_the_f9_f10_rules():
    out = load_text("pydyna_model", SKILL)
    for rule in ("localize_includes(path, dry_run=true) first", "A BLOCKED result is final for this request",
                 "Never retry a BLOCKED change with model_edit", "suggest shell commands (sed, awk, perl)",
                 "report the file as unchanged and stop"):
        assert rule.lower() in out.lower(), rule
    assert sorted(p.name for p in (BUILTIN / SKILL).iterdir()) == ["instructions.md", "skill.yaml"]  # no code


def test_the_f9_f10_model_instructions_are_kept_and_point_to_the_skill():
    instructions = MODEL.instructions if isinstance(MODEL.instructions, str) else str(MODEL.instructions)
    assert F9_F10 in instructions                                       # unchanged during the pilot
    assert f'load_skill("{SKILL}") FIRST, before\n   localize_includes' in instructions


def runtime(tmp_path, model_out, local, answers):
    ctx, work, remote, asked, data = setup(tmp_path, local=local)
    deck = str(work / DECK)
    top = FakeModel([tool_call("pydyna_agent", {"input": REQUEST}, "c1"), text("reported")])
    outputs = {"pydyna": [tool_call("pydyna_model_agent", {"input": f"Edit {deck} and remove the path."}, "p1"),
                          text("reported")],
               "pydyna_model": model_out}
    members = {}

    def models(spec, parent):
        members.setdefault(spec.name, FakeModel(list(outputs.get(spec.name, [text("ok")]))))
        return members[spec.name]
    rt = ChampionRuntime(ctx.config, model=top, audit=AuditLog(), level="1.2",
                         agent_factory=lambda model: orch.build_orchestrator(
                             model, [pydyna.PYDYNA, linux.LINUX], ctx.config, models=models))
    rt.context.level = ctx.level
    queue = list(answers)

    def approver(request):
        asked.append(request)
        return queue.pop(0) if request.tool == "file_edit" else True
    rt.context.approver = approver
    return rt, work, remote, asked, data


def order(rt):
    return [(n, r["tool"], r["decision"]) for n, r in enumerate(rt.audit.recent(80))  # oldest first
            if r["tool"] in ("load_skill", "localize_includes", "file_edit", "model_edit")]


def test_all_includes_present_skill_first_dry_run_one_approval_change_and_byte_identical_undo(tmp_path):
    steps = [tool_call("load_skill", {"skill_id": SKILL}, "m1"),
             tool_call("localize_includes", {"path": DECK, "dry_run": True}, "m2"),
             tool_call("localize_includes", {"path": DECK}, "m3"),
             text("localized")]
    rt, work, remote, asked, data = runtime(tmp_path, steps, NAMES, answers=[True])
    turn = asyncio.run(rt.ask(REQUEST))
    rows = order(rt)
    first_load = next(i for i, r in enumerate(rows) if r[1:] == ("load_skill", "allow"))
    # a successful localize_includes is audited through model_edit's file_edit rows (F9/F10 path, unchanged)
    first_localize = next(i for i, r in enumerate(rows) if r[1] in ("localize_includes", "file_edit"))
    assert first_load < first_localize, rows                               # the skill was loaded first
    assert [r[1:] for r in rows][0] == ("load_skill", "allow")
    assert [a.tool for a in asked if a.tool == "file_edit"] == ["file_edit"]  # exactly one approval
    assert (work / DECK).read_bytes() == localized(data, remote)
    assert "PASSED - change #" in turn.text, turn.text
    undo(rt.context)
    assert (work / DECK).read_bytes() == data                              # byte-identical after /undo


def test_missing_include_skill_first_blocked_zero_prompts_no_change(tmp_path):
    steps = [tool_call("load_skill", {"skill_id": SKILL}, "m1"),
             tool_call("localize_includes", {"path": DECK, "dry_run": True}, "m2"),
             text(f"{MISSING} is missing; nothing was changed")]
    rt, work, remote, asked, data = runtime(tmp_path, steps, [n for n in NAMES if n != MISSING], answers=[True])
    before = hashlib.sha256((work / DECK).read_bytes()).hexdigest()
    turn = asyncio.run(rt.ask(REQUEST))
    rows = order(rt)
    assert [r[1:] for r in rows] == [("load_skill", "allow"), ("localize_includes", "deny")], rows
    assert [a for a in asked if a.tool == "file_edit"] == []               # zero approval prompts
    assert hashlib.sha256((work / DECK).read_bytes()).hexdigest() == before and rt.audit.change_count() == 0
    assert "FAILED - nothing was changed" in turn.text, turn.text
