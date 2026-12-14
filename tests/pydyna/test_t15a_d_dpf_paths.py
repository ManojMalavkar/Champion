"""T1.5a-D (step 12, U2 / AC2): DPF result-file paths must be literal and checked; computed paths are refused."""

from champion.specialists.pydyna.dpf_run import computed_dpf_paths


def test_literal_paths_pass():
    text = ("from ansys.dpf import core as dpf\n"
            "ds = dpf.DataSources('/data/run/d3plot')\n"
            "ds.set_result_file_path('/data/run/d3plot', 'd3plot')\n"
            "model = dpf.Model(ds)\n"
            "m2 = dpf.Model('/data/run/d3plot')\n")
    assert computed_dpf_paths(text) == []


def test_module_level_literal_constants_pass_and_the_templates_too():
    from champion.specialists.pydyna import dpf_templates as dt
    text = ("from pathlib import Path\nfrom ansys.dpf import core as dpf\nBINOUT = Path('/data/run/binout')\n"
            "ds = dpf.DataSources()\nds.set_result_file_path(str(BINOUT), 'binout')\n")
    assert computed_dpf_paths(text) == []
    reassigned = text + "BINOUT = Path(input())\n"
    assert computed_dpf_paths(reassigned)  # bound twice: not a constant
    names = [item["name"] for item in dt.listing()]
    assert names
    for name in names:
        assert computed_dpf_paths(dt.get(name).code) == [], name


def test_computed_paths_are_found():
    text = ("import os\nfrom ansys.dpf import core as dpf\n"
            "base = os.environ['HOME']\n"
            "ds = dpf.DataSources(base + '/d3plot')\n"
            "ds.set_result_file_path(f'{base}/d3plot')\n"
            "ds.add_file_path(filepath=os.path.join(base, 'x'))\n"
            "model = dpf.Model(os.path.join(base, 'd3plot'))\n")
    found = computed_dpf_paths(text)
    assert [f.split(":")[0] for f in found] == ["line 4", "line 5", "line 6", "line 7"], found


def test_run_dpf_script_refuses_a_computed_path_before_any_prompt(tmp_path):
    import inspect
    from champion.specialists.pydyna import dpf_run
    source = inspect.getsource(dpf_run.run_script)
    # the refusal comes before the server is obtained and before m3.run_script (the approval prompt)
    assert source.index("computed_dpf_paths") < source.index("obtain_server") < source.index("m3.run_script")
    assert "an approval \"\n                        \"cannot allow this" in source or "cannot allow this" in source
