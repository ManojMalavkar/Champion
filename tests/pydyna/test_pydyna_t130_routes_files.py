"""CR-16.1 member routes for PyDyna, T1.1.4 (explain), T1.2.6 (Code reads a file), T1.3.2 (DPF writes).

Linux 30 Nov 2026 (5dede1f / 4de8e28): PyDyna rewrote the user's words for its sub-agents; "Explain
*MAT_024." got the fields table; shell_part.py existed and Code (no read tool) invented the SHA-256 for
file_write; "Write a PyDPF script energies.py ..." gave the code but no file (DPF had no file tools).
"""

import asyncio
import hashlib

import pytest
from fake_model import FakeModel, text, tool_call

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.specialists.pydyna import CODE, DPF_CORE, DPF_POST, KEYWORD, PYDYNA
from champion.specialists.pydyna import dpf_templates as dt
from champion.specialists.pydyna import guard
from champion.specialists.pydyna import templates as tpl
from champion.storage.audit import AuditLog

ROUTES = tuple((m.tool_name, m.route_patterns) for m in PYDYNA.members)
MEMBERS = {m.tool_name for m in PYDYNA.members}
SHELL = ("Write a PyDyna script shell_part.py that builds a deck with one shell part: steel *MAT_024, "
         "1.5 mm shells, 4 nodes and 1 quad element.")
ENERGIES = "Write a PyDPF script energies.py that writes the global energies of binout0000 to a CSV."


@pytest.mark.parametrize("message, member", [
    ("Explain *MAT_024.", "pydyna_keyword_agent"),
    ("What is the difference between *MAT_024 and *MAT_003?", "pydyna_keyword_agent"),
    ("check these *SECTION_SHELL values: T1=1.5", "pydyna_keyword_agent"),
    (SHELL, "pydyna_code_agent"),
    ("check my PyDyna script build_deck.py", "pydyna_code_agent"),
    (ENERGIES, "pydyna_dpf_core_agent"),
    ("Which DPF operator gives section forces from binout?", "pydyna_dpf_core_agent"),
    ("Search the PyDPF-Post documentation for section force from binout.", "pydyna_dpf_post_agent"),
    ("Which material model for aluminium extrusions?", None),
])
def test_the_linux_messages_go_to_one_sub_agent(message, member):
    assert orch.route_choice(message, ROUTES, MEMBERS) == member


@pytest.fixture
def config(tmp_path):
    work = (tmp_path / "work").resolve()
    work.mkdir()
    (tmp_path / "c.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{work}'\n")
    return load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path)


def runtime(config, models, level="1.2"):
    return ChampionRuntime(config, model=FakeModel([]), audit=AuditLog(), level=level,
                           agent_factory=lambda model: orch.build_orchestrator(
                               model, [PYDYNA], config,
                               models=lambda spec, parent: models.get(spec.name) or FakeModel([text("x")])))


def outputs(model, tool):
    found = []
    for call in model.calls:
        names = {i.get("call_id"): i.get("name") for i in call["input"]
                 if isinstance(i, dict) and i.get("type") == "function_call"}
        found += [i["output"] for i in call["input"] if isinstance(i, dict)
                  and i.get("type") == "function_call_output" and names.get(i["call_id"]) == tool
                  and i["output"] not in found]
    return found


def tools_offered(model):
    return model.calls[0]["tools"]


def test_t114_explain_goes_to_keyword_with_the_users_words_and_not_to_keyword_fields(config):
    group, keyword = FakeModel([]), FakeModel([text("*MAT_024 is piecewise linear plasticity ...")])
    turn = asyncio.run(runtime(config, {"pydyna": group, "pydyna_keyword": keyword}).ask("Explain *MAT_024."))
    assert group.calls == [] and str(keyword.calls[0]["input"]).count("Explain *MAT_024.") == 1
    assert turn.text.startswith(orch.VERBATIM_HEADER.format(agent="PyDyna/Keyword"))
    rules = " ".join(KEYWORD.instructions.split())
    assert "never keyword_fields. lookup_keyword, then answer in your own words" in rules


def test_t126_code_reads_an_existing_file_and_replaces_it_with_its_sha256(config):
    work = config.get("execution.working_directory")
    old = 'print("old")\n'
    target = __import__("pathlib").Path(work, "shell_part.py")
    target.write_text(old)
    digest, new = hashlib.sha256(old.encode()).hexdigest(), tpl.MATERIAL_SECTION_PART.code
    code = FakeModel([tool_call("file_create", {"path": "shell_part.py", "content": new}, "c1"),
                      tool_call("filesystem_read", {"path": "shell_part.py"}, "c2"),
                      tool_call("file_write", {"path": "shell_part.py", "content": new, "expected_sha256": digest}, "c3"),
                      text("replaced")])
    group = FakeModel([])
    rt = runtime(config, {"pydyna": group, "pydyna_code": code})
    asked = []
    rt.context.approver = lambda request: asked.append(request) or True  # the user approves the replace
    asyncio.run(rt.ask(SHELL))
    assert group.calls == [] and SHELL in str(code.calls[0]["input"]) and len(asked) == 1
    assert "filesystem_read" in tools_offered(code)
    assert "already exists" in outputs(code, "file_create")[0]
    assert f"SHA-256 {digest}" in outputs(code, "filesystem_read")[0]
    assert target.read_text() == new and guard.CHECKED in outputs(code, "file_write")[0]
    assert "Never guess or invent a SHA-256" in " ".join(CODE.instructions.split())


def test_t126_code_can_read_at_level_1_1_but_not_write(config):
    code = FakeModel([text("read only")])
    asyncio.run(runtime(config, {"pydyna": FakeModel([]), "pydyna_code": code}, level="1.1").ask(SHELL))
    offered = tools_offered(code)
    assert "filesystem_read" in offered and "file_create" not in offered and "file_write" not in offered


def test_t132_dpf_core_saves_the_script_and_champion_checks_it(config):
    pytest.importorskip("ansys.dpf.core")
    script = dt.get("binout_global_energies").code
    dpf = FakeModel([tool_call("file_create", {"path": "energies.py", "content": script}), text("saved")])
    group = FakeModel([])
    asyncio.run(runtime(config, {"pydyna": group, "pydyna_dpf_core": dpf}).ask(ENERGIES))
    work = __import__("pathlib").Path(config.get("execution.working_directory"))
    assert group.calls == [] and ENERGIES in str(dpf.calls[0]["input"])
    assert (work / "energies.py").read_text() == script
    out = outputs(dpf, "file_create")[0]
    checks = out.split(guard.CHECKED)[1]
    assert "\ncheck_dpf_script: " in checks and "code_check" in checks and '"ok": true' in checks


@pytest.mark.parametrize("spec", [DPF_CORE, DPF_POST])
def test_t132_both_dpf_agents_have_the_guarded_file_tools_and_the_rules(spec):
    assert {"filesystem_read", "file_create", "file_edit", "file_write", "code_check",
            "check_dpf_script"} <= set(spec.tool_names)
    rules = " ".join(spec.instructions.split())
    assert "then file_create with that .py name" in rules and "never guess a SHA-256" in rules
    assert "no extra libraries (such as pandas) unless the user asks" in rules


def test_t132_dpf_write_is_refused_for_a_bad_name_and_offered_only_with_edit(config):
    dpf = FakeModel([tool_call("file_create", {"path": "pandas.py", "content": "x = 1\n"}), text("refused")])
    asyncio.run(runtime(config, {"pydyna": FakeModel([]), "pydyna_dpf_core": dpf}).ask(ENERGIES))
    assert outputs(dpf, "file_create")[0].startswith("BLOCKED:")
    work = __import__("pathlib").Path(config.get("execution.working_directory"))
    assert not (work / "pandas.py").exists()
    readonly = FakeModel([text("code only")])
    asyncio.run(runtime(config, {"pydyna": FakeModel([]), "pydyna_dpf_core": readonly}, level="1.1").ask(ENERGIES))
    assert "file_create" not in tools_offered(readonly) and "filesystem_read" in tools_offered(readonly)


def test_t132_check_dpf_script_counts_as_the_script_check():
    state = guard.Attempts()
    state.wrote("v0")
    assert state.validated("code_check", True, "", "e.py") is None
    assert state.validated("check_dpf_script", True, "", "e.py") == "e.py: both checks pass"
    state.wrote("v1")
    state.validated("check_dpf_script", False, "p", "e.py")
    state.wrote("v2")
    state.validated("code_check", True, "", "e.py")
    assert "correction count reset" in state.validated("check_dpf_script", True, "", "e.py")
    assert guard.validator_tool(DPF_CORE.tools[DPF_CORE.tool_names.index("check_dpf_script")])
