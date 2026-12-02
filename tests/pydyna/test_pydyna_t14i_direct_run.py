"""T1.4i: a saved DPF script is run directly (no filesystem_read or check before run_dpf_script)."""

import pytest

from champion.specialists.pydyna import DPF_CORE, DPF_POST

RULE = ("To run a saved script, call\n  run_dpf_script(path) directly: it reads and checks the file itself, so do not "
        "filesystem_read\n  or check_dpf_script it first, except to change it")


@pytest.mark.parametrize("spec", [DPF_CORE, DPF_POST], ids=lambda s: s.name)
def test_both_dpf_agents_run_a_saved_script_directly(spec):
    assert RULE in spec.instructions and "run_dpf_script" in spec.tool_names
