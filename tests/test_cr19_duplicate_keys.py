"""CR-19: a key given twice in one YAML mapping is refused (config.yaml, access.yaml, manifest, examples)."""

import os

import pytest
import yaml

from champion.cli import main
from champion.core import yaml_unique
from champion.core.config import ConfigError, load_config
from champion.policy.access import AccessError, load_saved

TWO_SECTIONS = """llm:
  model_id: m
pydyna:
  dpf_server_idle_minutes: 2
execution:
  timeout_seconds: 60
pydyna:
  dpf_server_command: /opt/dpf/Ans.Dpf.Grpc.sh
"""


def write(tmp_path, text, name="config.yaml"):
    file = tmp_path / name
    file.write_text(text)
    return file


def test_two_pydyna_sections_stop_champion_with_the_file_the_key_and_both_lines(tmp_path):
    file = write(tmp_path, TWO_SECTIONS)
    with pytest.raises(ConfigError) as caught:
        load_config(file, env={}, cwd=tmp_path)
    message = str(caught.value)
    assert str(file) in message and "'pydyna' appears twice (line 3 and line 7)" in message
    assert "keep only the last" in message and "Merge them into one" in message


def test_a_repeated_nested_key_is_found_too(tmp_path):
    file = write(tmp_path, "llm:\n  model_id: m\nexecution:\n  timeout_seconds: 60\n  max_output_chars: 100\n"
                           "  timeout_seconds: 90\n")
    with pytest.raises(ConfigError, match=r"'timeout_seconds' appears twice \(line 4 and line 6\)"):
        load_config(file, env={}, cwd=tmp_path)


def test_one_section_still_loads_and_the_same_key_in_two_sections_is_fine(tmp_path):
    file = write(tmp_path, "llm:\n  model_id: m\nexecution:\n  timeout_seconds: 60\nedit:\n  full_backup: false\n")
    assert load_config(file, env={}, cwd=tmp_path).get("execution.timeout_seconds") == 60
    assert yaml_unique.load("a:\n  x: 1\nb:\n  x: 2\n") == {"a": {"x": 1}, "b": {"x": 2}}
    assert yaml_unique.load("- {x: 1}\n- {x: 2}\n") == [{"x": 1}, {"x": 2}]


def test_champ_stops_with_the_message(tmp_path, capsys):
    file = write(tmp_path, TWO_SECTIONS)
    assert main(["--config", str(file), "doctor"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("Config error:") and "'pydyna' appears twice (line 3 and line 7)" in err


def test_access_file_with_a_repeated_key_is_not_used(tmp_path):
    file = write(tmp_path, "preset: '1.2'\nworking: edit\npreset: '2.2'\n", "access.yaml")
    os.chmod(file, 0o600)
    with pytest.raises(AccessError, match=r"'preset' appears twice \(line 1 and line 3\)"):
        load_saved(file)


def test_the_program_manifest_uses_the_same_loader():
    from champion.programs import manifest
    assert manifest._UniqueKeyLoader is yaml_unique.UniqueKeyLoader
    with pytest.raises(yaml_unique.DuplicateKeyError):
        yaml.load("programs: []\nprograms: []\n", Loader=manifest._UniqueKeyLoader)  # noqa: S506


@pytest.mark.track_agents  # sees the agents' config sections (tests/conftest.py)
def test_an_example_file_with_a_repeated_key_is_reported(tmp_path):
    from champion.core.config import _load_agent_sections, config_sections, example_fragment_problems
    _load_agent_sections()
    sections = config_sections()
    if not sections:
        pytest.skip("no agent config sections on this branch")
    section = sections[0]
    for other in sections:
        write(tmp_path, yaml.safe_dump({other.name: dict(other.defaults)}), f"{other.name}.yaml")
    write(tmp_path, f"{section.name}: {{}}\n{section.name}: {{}}\n", f"{section.name}.yaml")
    assert any("appears twice (line 1 and line 2)" in p for p in example_fragment_problems(tmp_path))
