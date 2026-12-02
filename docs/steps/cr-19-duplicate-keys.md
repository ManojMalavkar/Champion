# CR-19: duplicate keys in config files are refused (2 Dec 2026)

Why: on Linux `config/config.yaml` had two `pydyna:` sections (lines 80 and 105). `yaml.safe_load` kept
only the last, so `pydyna.dpf_server_idle_minutes: 2` and the other keys of the first section were ignored
without a word (the DPF server got 7200 s idle).

Now `champion/core/yaml_unique.py` (the unique-key loader of the M2 manifest, moved and shared) refuses a key
given twice in one mapping, at any level, and names both lines:

    Config error: /path/config/config.yaml: key 'pydyna' appears twice (line 80 and line 105); YAML would
    keep only the last and ignore the first. Merge them into one

Used for config.yaml (`champ` stops, exit 2), access.yaml (not used, AccessError), the program manifest
and the config examples check. The same key in two different sections is fine.

What to do: merge the two sections into one `pydyna:` mapping, keeping every key of both (for example
`dpf_server_command`, `dpf_server_env` and `dpf_server_idle_minutes`), then start `champ` again.

Tests `tests/test_cr19_duplicate_keys.py` (7; the examples test runs on branches with agent sections).
Mutations C1-C4 caught. Serverless main suite 658 passed, 1 skipped.

Linux check (pending): with the current config.yaml (two `pydyna:` sections) `champ` must stop with the
message above and both line numbers; after merging, `champ pydyna chat` starts as before.
