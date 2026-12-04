"""DPF energies template: each value's time comes from its scoping id (Linux 4 Dec 2026: 2034 times in the
binout, 1001 energy values with ids 1, 3, 5, ... 2032; zip paired them wrongly)."""

import csv
import json
from types import SimpleNamespace

import pytest

from champion.specialists.pydyna import dpf_templates as dt

TIMES = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5]  # all outputs of the binout; the energies are at steps 1, 3, 5


def fields(ids, data):
    return [SimpleNamespace(scoping=SimpleNamespace(ids=ids), data=data)]


def container(ids, data):
    found = fields(ids, data)
    found_container = SimpleNamespace(time_freq_support=SimpleNamespace(
        time_frequencies=SimpleNamespace(data=TIMES)), __getitem__=None)

    class Container(list):
        time_freq_support = found_container.time_freq_support
    return Container(found)


def fake_dpf():
    def operator(ids, data):
        return lambda data_sources: SimpleNamespace(outputs=SimpleNamespace(fields_container=lambda: container(ids, data)))
    result = SimpleNamespace(global_kinetic_energy=operator([1, 3, 5], [10.0, 11.0, 12.0]),
                             global_internal_energy=operator([1, 5], [1.0, 3.0]),  # no value at step 3
                             global_total_energy=operator([1, 3, 5], [20.0, 21.0, 22.0]))
    return SimpleNamespace(DataSources=lambda: SimpleNamespace(set_result_file_path=lambda path, kind: None),
                           operators=SimpleNamespace(result=result))


def test_each_energy_value_gets_the_time_of_its_own_step(tmp_path):
    code = dt.get("binout_global_energies").code
    assert "from ansys.dpf import core as dpf\n" in code
    script = tmp_path / "energies.py"
    exec(compile(code.replace("from ansys.dpf import core as dpf\n", ""), str(script), "exec"),
         {"__file__": str(script), "__name__": "__main__", "dpf": fake_dpf()})
    rows = list(csv.reader((tmp_path / "energies.csv").open()))
    assert rows == [["time", "kinetic", "internal", "total"], ["0.0", "10.0", "1.0", "20.0"],
                    ["1.0", "11.0", "", "21.0"], ["2.0", "12.0", "3.0", "22.0"]]


def test_the_template_still_passes_the_installed_api_check(tmp_path):
    pytest.importorskip("ansys.dpf.core")
    from champion.specialists.pydyna.tools import installed_dpf_catalog
    from champion.specialists.pydyna import api_check
    result = api_check.check_source(installed_dpf_catalog(), dt.get("binout_global_energies").code, "script")
    assert result["ok"] is True and result["errors"] == 0, result["issues"]
    assert result["checked"]["attributes"] > 0  # the scoping.ids and time_frequencies.data look-ups were checked
