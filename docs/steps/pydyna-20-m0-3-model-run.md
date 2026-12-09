# T1.5a-M0.3 run_model_script (9 Dec 2026)

Shared part (CR-23.10, `execution/scripts.py`): `ScriptRun.expand_inputs(context, inputs) -> (inputs, run_files,
lines)` (trusted code adds inputs, writes Champion's own files into the run folder before the run, adds result
lines that do not come from the script; PolicyDenied refuses before any prompt), `ScriptRun.max_inputs`,
`make_script_tool(..., spec_options=...)`. Run files are not listed as written by the script; `run.json`
`champion_lines`.

PyDyna part (`champion/specialists/pydyna/model_run.py`): `run_model_script(path, inputs=["model=<deck>"])` on
make_script_tool (no new framework): `model_tree` finds the include tree and checks access per file; every readable
file is bound (identity re-checked before the run) and only those may be read (CR-23.9); `model_files.json` (tree
with statuses) is written into the run folder; static check = M3 rules + literal paths + the installed PyDyna API
check when the script imports ansys.dyna; reviewer and approval as every M3 run. After the run, result.json
contract 1.0 (schema_version in (1.0), status success|failed, inputs object, method string, results object,
finite numbers, a script cannot set engineering_verified true, <= 5 MB): missing / invalid / status failed ->
Run FAILED. Champion's lines name every include that was not read (missing / not authorized / not a file) and say
the results are INCOMPLETE.

Tests `tests/pydyna/test_t15a_m0_model_run.py` (7, AM2 + AM3) with the plain-Python script
`tests/pydyna/m0_materials_script.py`: all 6 materials of the readable files with ID, keyword and source file
(the unauthorized include's material absent), NOT READ lines, a script opening the unauthorized include or an
unbound readable file is stopped by the guard, missing / invalid result.json fails, only `model=`, a root without
access is refused, the 3-run limit. With reads_only_inputs and the contract check off, 4 fail (checked).
