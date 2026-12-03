# Linux checks for the work of 2 Dec 2026 (main and track/pydyna)

Run everything inside `venv`.

## 0. First: config.yaml (CR-19)

CR-19 now refuses a key given twice. If `config/config.yaml` of the PyDyna checkout still has two `pydyna:`
sections (lines 80 and 105 on 2 Dec), `champ` stops with
`Config error: .../config.yaml: key 'pydyna' appears twice (line 80 and line 105); ...`.
That is the expected CR-19 check. Merge both sections into one `pydyna:` mapping, keeping every key of both
(`dpf_server_command`, `dpf_server_env`, `dpf_server_idle_minutes` and the others), then:

    grep -n '^pydyna:' config/config.yaml       # one line only

## 1. main checkout (`Champion`)

    git pull
    python -m pytest -q -p no:cacheprovider tests/test_m3_scripts.py tests/test_m3b_review.py tests/test_cr19_duplicate_keys.py
    #   expect 38 passed, 1 skipped (the CR-19 examples test needs agent sections)
    python -m pytest -q -p no:cacheprovider                    # expect 662 passed, 1 skipped

## 2. PyDyna checkout (`Champion-pydyna`)

    git pull
    python -m pytest -q -p no:cacheprovider tests/pydyna/test_pydyna_t14g_deck_run.py \
        tests/pydyna/test_pydyna_t14h_reap.py tests/pydyna/test_pydyna_t14i_direct_run.py   # expect 20 passed
    python -m pytest -q -p no:cacheprovider                    # expect 992 passed, 5 skipped

## 3. Live, `champ pydyna chat`

1. T1.4g: "Write a PyDyna script shell_part.py with a material, a section and one shell part", then
   "Run the PyDyna script shell_part.py". Expect the reviewer's verdict in the approval prompt (M3b; if the
   atlas model does not answer with the JSON verdict the run is refused "not the expected JSON verdict":
   fail closed, report it), `y`, `Run: PASSED`, the .k file in `champion_runs/<date-time>-shell_part-<sha8>/`
   with its first lines, and "Change #N: the run folder".
2. M3c: `/changes` lists the run folder; `/undo` removes it (the script stays).
3. T1.4i.1 (3 Dec, after the rule alone failed): "Run energies.py" shows exactly one tool line
   `[PyDyna/DPF-Core] -> run_dpf_script({"path": "energies.py"})` (no pydyna_agent / filesystem_read /
   check_dpf_script lines), the approval, then "PyDyna/DPF-Core answered directly with run_dpf_script ..."
   and `[0 tokens, 0 model call(s)]`. Same for "Run the PyDyna script shell_part.py" (run_pydyna_script).
   Decline once (n): the refusal is shown, no second prompt. "Run energies.py and plot it" still goes to the
   models.
4. T1.4h: after a run, `PYTHONPATH=$PWD python -m champion.specialists.pydyna.dpfctl stop` in a second
   terminal; wait 10 s; `ps -u $USER -o pid,stat,args | grep -i '[A]ns.Dpf'` shows no `Z` line while the
   chat is still open.
5. Idle stop (pending since 2 Dec, needs step 0): `dpf_server_idle_minutes: 2`, new chat, "Run energies.py.",
   `/exit`; `~/.champion/dpf_server/server.json` shows `"idle_seconds": 120.0`; after 3 min no server in
   `ps` / `ss -ltnp`. Put the idle time back afterwards.
