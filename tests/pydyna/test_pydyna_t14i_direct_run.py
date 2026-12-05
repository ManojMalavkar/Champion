"""T1.4i: a saved DPF script is run directly (no filesystem_read or check before run_dpf_script)."""

import pytest

from champion.specialists.pydyna import DPF_CORE, DPF_POST

RULE = ("To run a saved script, call\n  run_dpf_script(path) directly: it reads and checks the file itself, so do not "
        "filesystem_read\n  or check_dpf_script it first, except to change it")


@pytest.mark.parametrize("spec", [DPF_CORE, DPF_POST], ids=lambda s: s.name)
def test_both_dpf_agents_run_a_saved_script_directly(spec):
    assert RULE in spec.instructions and "run_dpf_script" in spec.tool_names



MATCHES = {  # T1.4i: plain run request -> the one agent Champion runs it with (None: the models decide)
    "Run energies.py.": "pydyna_dpf_core", "run energies.py": "pydyna_dpf_core",
    "Please run the script energies.py": "pydyna_dpf_core", "execute ./energies.py": "pydyna_dpf_core",
    "Re-run my energies.py": "pydyna_dpf_core", "Run the PyDPF script energies.py.": "pydyna_dpf_core",
    "Run the python script energies.py": "pydyna_dpf_core",
    "Run the PyDPF-Post script post.py": "pydyna_dpf_post", "run the dpf-post script post.py": "pydyna_dpf_post",
    "Run the PyDyna script shell_part.py": "pydyna_code", "Run the deck script build_deck.py": "pydyna_code",
    "Run energies.py and plot the kinetic energy.": None, "Fix energies.py and run it": None,
    "Run energies.py, a.py": None, "Run ../energies.py": None, "Run /tmp/energies.py": None,
    "Write a PyDyna script shell_part.py": None, "Run energies.txt": None, "run": None,
}


@pytest.mark.parametrize("words", sorted(MATCHES))
def test_a_plain_run_request_matches_one_agent_and_anything_more_none(words):
    from champion.specialists.pydyna import CODE
    hits = [spec.name for spec in (CODE, DPF_POST, DPF_CORE)
            for direct in spec.direct_answers if direct.match(words) is not None]
    assert hits == ([] if MATCHES[words] is None else [MATCHES[words]])


def test_the_three_run_direct_answers_are_final_and_use_the_agents_run_tool():
    from champion.specialists.pydyna import CODE
    for spec, tool in ((CODE, "run_pydyna_script"), (DPF_POST, "run_dpf_script"), (DPF_CORE, "run_dpf_script")):
        direct, docs = spec.direct_answers  # T1.3.4: the docs search comes second and is not final
        assert direct.tool == tool and direct.final is True and tool in spec.tool_names
        assert docs.tool == "docs_hits" and docs.final is False
