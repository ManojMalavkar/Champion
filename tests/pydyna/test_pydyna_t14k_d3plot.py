"""T1.4k (Linux 7 Dec 2026): d3plot results through DPF-Core readers only. numpy on np.asarray(field.data)
crashed (segmentation fault); PyDPF-Post result calls and DPF math operators were refused ("License check
failed"). A copy of the field data with the maths in numpy passed without a licence."""

import ast
import json
from types import SimpleNamespace

from champion.specialists.pydyna import DPF_CORE, DPF_POST
from champion.specialists.pydyna import dpf_templates as dtpl
from champion.specialists.pydyna import tools as pt
from champion.tools.checks import _check_text

D3PLOT = dtpl.D3PLOT_MAX_DISPLACEMENT


def test_the_d3plot_template_is_listed_frozen_and_passes_both_checks():
    assert dtpl.get("d3plot_max_displacement") is D3PLOT
    assert "d3plot_max_displacement" in [t["name"] for t in dtpl.listing()]
    result = json.loads(pt.script_check(SimpleNamespace(user_request=""), pt.installed_dpf_catalog(), code=D3PLOT.code))
    assert (result["ok"], result["errors"], result["warnings"]) == (True, 0, 0)
    assert _check_text("python", D3PLOT.code, "d3plot_max_displacement.py") is None


def test_it_copies_the_field_data_and_uses_no_licensed_call():
    code = D3PLOT.code
    assert "np.array(field.data, dtype=float, copy=True)" in code and "np.asarray(field.data" not in code
    assert "ansys.dpf.post" not in code and "np.linalg" not in code
    assert "norm_fc" not in code and "min_max" not in code and "dpf.operators.math" not in code
    assert '"d3plot")' in code and "model.results.displacement(time_scoping=[set_id]).eval()" in code


def test_it_reads_the_d3plot_and_writes_only_its_csv():
    calls = [n.func.attr for n in ast.walk(ast.parse(D3PLOT.code))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    assert "set_result_file_path" in calls and calls.count("open") == 1 and "write_text" not in calls
    assert 'with_suffix(".csv")' in D3PLOT.code
    assert pt.installed_dpf_catalog().lookup("ops.result.displacement")["kind"] == "operator"


def test_both_dpf_sub_agents_have_the_copy_and_licence_rules():
    for spec in (DPF_POST, DPF_CORE):
        text = spec.instructions
        assert "dpf_template d3plot_max_displacement" in text
        assert "np.array(field.data, dtype=float, copy=True)" in text and "never np.asarray(field.data)" in text
        assert "License check failed" in text and "do not try other licensed operators" in text
