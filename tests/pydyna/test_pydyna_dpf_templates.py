"""T1.3.1: checked PyDPF starter scripts (dpf_template) for DPF-Post and DPF-Core."""

import ast
import asyncio
import dataclasses
import json
from types import SimpleNamespace

import pytest
from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.core.config import load_config
from champion.core.context import ChampionContext
from champion.specialists.pydyna import DPF_CORE, DPF_POST
from champion.specialists.pydyna import dpf_templates as dtpl
from champion.specialists.pydyna import tools as pt
from champion.specialists.pydyna.templates import TemplateChanged
from champion.storage.audit import AuditLog
from champion.tools.checks import _check_text

ENERGIES = dtpl.BINOUT_GLOBAL_ENERGIES


def test_the_energy_template_passes_check_dpf_script_and_code_check():
    result = json.loads(pt.script_check(SimpleNamespace(user_request=""), pt.installed_dpf_catalog(), code=ENERGIES.code))
    assert (result["ok"], result["errors"], result["warnings"]) == (True, 0, 0) and result["checked"]["imports"] == 1
    assert _check_text("python", ENERGIES.code, "binout_global_energies.py") is None


def test_every_operator_is_an_lsdyna_reader_with_a_data_sources_pin_and_used_in_the_code():
    catalog = pt.installed_dpf_catalog()
    for name in ENERGIES.operators:
        record = catalog.lookup(name)
        assert record["kind"] == "operator" and record["lsdyna"] and "data_sources" in [p["name"] for p in record["inputs"]]
        assert f"dpf.operators.result.{name.split('.')[-1]}(data_sources=data_sources)" in ENERGIES.code


def test_the_script_reads_the_binout_and_writes_only_its_csv():
    tree = ast.parse(ENERGIES.code)
    calls = [node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)]
    assert "set_result_file_path" in calls and calls.count("open") == 1 and "write_text" not in calls
    assert '"binout")' in ENERGIES.code and 'with_suffix(".csv")' in ENERGIES.code


def test_templates_are_frozen_and_checked_by_sha256(monkeypatch):
    with pytest.raises(dataclasses.FrozenInstanceError):
        ENERGIES.code = "x"
    with pytest.raises(TypeError):
        dtpl.TEMPLATES["other"] = ENERGIES
    assert dtpl.get("Binout-Global-Energies") is ENERGIES
    changed = dataclasses.replace(ENERGIES, code=ENERGIES.code + "# changed\n")
    monkeypatch.setattr(dtpl, "TEMPLATES", {"binout_global_energies": changed})
    with pytest.raises(TemplateChanged):
        dtpl.get("binout_global_energies")
    with pytest.raises(KeyError, match="binout_global_energies"):
        dtpl.get("section_forces")


def call(tmp_path, name):
    (tmp_path / "work").mkdir(exist_ok=True)
    (tmp_path / "c.yaml").write_text(f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n")
    context = ChampionContext.from_config(load_config(tmp_path / "c.yaml", env={}, cwd=tmp_path), level="1.1",
                                          audit=AuditLog())
    raw = json.dumps({"name": name})
    tc = ToolContext(context, usage=Usage(), tool_name="dpf_template", tool_call_id="t1", tool_arguments=raw)
    return asyncio.run(pt.dpf_template.on_invoke_tool(tc, raw))


def test_the_tool_gives_the_list_with_what_is_not_available_and_one_template(tmp_path):
    listing = json.loads(call(tmp_path, ""))
    assert [t["name"] for t in listing["templates"]] == ["binout_global_energies", "d3plot_max_displacement"]  # T1.4k
    assert "section force" in listing["not_available"]
    one = json.loads(call(tmp_path, "binout_global_energies"))
    assert one["code"] == ENERGIES.code and one["sha256"] == ENERGIES.sha256
    assert one["compatibility"].startswith("checked with the installed ansys-dpf-core")
    assert call(tmp_path, "nope").startswith("ERROR:")


def test_both_dpf_sub_agents_have_the_tool_and_the_rule():
    for spec in (DPF_POST, DPF_CORE):
        assert "dpf_template" in spec.tool_names
        assert "dpf_template binout_global_energies" in spec.instructions and "SECFORC" in spec.instructions


def test_the_installed_dpf_has_no_section_force_reader():
    hits = pt.installed_dpf_catalog().find_operators("section force", True, None, 20)
    assert not [h["operator"] for h in hits if "section" in h["operator"]]
