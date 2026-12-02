# T1.4g: PyDyna deck scripts run with M3 (2 Dec 2026)

The Code sub-agent gets `run_pydyna_script` (M3 `make_script_tool`, host Python). A saved PyDyna script
runs only when the user's request asks to run it:

1. M3a static check (no programs, network, native code, deletes ...) plus the extra check
   `pydyna_run_findings`: the script must import `ansys.dyna.core` (else not run; a PyDPF script is pointed
   to `run_dpf_script`), and `check_pydyna_script` errors against the installed API refuse the run; its
   warnings are shown.
2. M3b reviewer (policy and intent; `execution.scripts.review`, fail closed).
3. The user's approval every run (class check, SHA-256 in the prompt), the file hashed again.
4. Run in `champion_runs/<date-time>-<name>-<sha8>/` in the working folder: the deck (.k) is written
   there, not next to the script; the result lists the files with their line count and first lines.

Routing: a run request that names PyDyna or a deck ("Run the PyDyna script build_deck.py", "Run the
deck script build_deck.py") goes to Code word for word; every other "run x.py" still goes to DPF-Core
(T1.4e, accepted on Linux). `run_dpf_script` on a PyDyna script says: "a PyDyna deck script runs with
run_pydyna_script (ask: Run the PyDyna script <name>)".

Code rules: run only on request, once; never claim an approval state the result does not give; report
run folder, exit code, PASSED/FAILED, files and lines as returned; no added units or meaning.

Tests `tests/pydyna/test_pydyna_t14g_deck_run.py` (16): routes (10), non-PyDyna and DPF scripts refused,
both templates pass the M3 check, both templates really run with ansys-dyna-core and write their .k in
the run folder, an API error is refused before any prompt. Updated: the Code agent's one run tool is
run_pydyna_script (approval always); no shell, program or run_dpf_script. Mutations G1-G5 caught.
Serverless track suite 977 passed, 5 skipped.

Linux check (pending):
1. `python -m pytest -q -p no:cacheprovider tests/pydyna/test_pydyna_t14g_deck_run.py` -> 16 passed.
2. `champ pydyna chat`: "Write a PyDyna script shell_part.py with a material, section and one shell part"
   then "Run the PyDyna script shell_part.py": reviewer verdict in the prompt (or a clear fail-closed
   refusal if the atlas model does not answer with the JSON verdict), approve with y, PASSED, the .k file
   in champion_runs/..., its first lines shown as they are.
3. "Run energies.py." still goes to DPF-Core and runs as before.
