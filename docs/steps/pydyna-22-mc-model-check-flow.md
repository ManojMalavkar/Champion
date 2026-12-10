# T1.5a-MC: first model-check vertical flow (9 Dec 2026)

Branch `work/model-check` (from `main` b7058c1), PLAN.md section "T1.5a-MC". User decisions D-MC1..D-MC10 there.

## What works now (serverless tests)
1. **Check** (existing M0 flow): the Model sub-agent writes a check script, `run_model_script` binds the root
   deck and every readable include, the script reads only those, writes `result.json`.
2. **Structured results (MC2)**: `results.checks` - id, description, source (user_request | checklist |
   exploratory, optional reference), outcome (passed | failed | not_applicable | not_verified), findings
   (file, line, entity, observed - files must be ones Champion bound), interpretation (AI text, kept apart),
   proposed corrections (never applied by the check). Champion's own status block: Script execution,
   Result schema, Engineering verification: NOT VERIFIED, Check implementation (script + SHA-256).
3. **Model identity (MC3)**: SHA-256 per readable file, content fingerprint of the sorted
   "relative-path SHA-256" lines; "INCOMPLETE" with the files not covered; never blocks the check. In the run
   result, `model_files.json` and `run.json` (`input_facts.model_identity`). Owner: Vehicle Model (T6).
4. **Mandatory approval (MC4, shared)**: `champion/policy/models.py`. Any change of a .k / .key / .dyn / .inc
   file (or a folder containing one) asks, whatever its size: file_edit, file_write, file_create,
   change_set_apply, files_organize, and shell commands whose checked write paths are model files (cp, touch,
   ...) or, for tar / mv / chmod, folders containing one (deletes already asked). The prompt shows the diff
   (up to 40 lines) for the edit tools, the command and model paths for shell. No / -q: nothing changes. Change list, audit and /undo unchanged.
5. **Correction and recheck (MC5)**: `model_edit` (Model sub-agent only) = core file_edit limited to readable
   files of the include tree of a model the user named (CR-23.7 `recent_model_files`). Instructions: apply
   only when the user asked; per correction read the file for its SHA-256, model_edit (asks); then run the
   same script again and report before / after with the new fingerprint.
6. **Check history (MC6, memory track T8.5a)**: only with `memory.enabled: true` (default false) and
   `memory.checks: true`: one SQLite row per run in `<memory.user_root>/checks.sqlite3` (mode 600) with root,
   fingerprint, identity complete, script + SHA-256, run folder, result.json SHA-256, the three statuses and
   one row per check. `/memory checks [ROOT]`. A history error adds "Check history (memory): NOT recorded" and a
   /memory problem; the check result and the run folder are unchanged.

7. **Model context (D-MC6, 10 Dec)**: program, release, variant, iteration (and load case) only from the user's own
   words in the request ("release R06", "variant: base"; without ':' / '=' a value needs a digit) and from
   `pydyna.model_context_patterns` (regular expressions with named groups on the root deck path; empty by
   default: no convention is assumed). Different values = CONFLICT (not set); missing ones = NOT ESTABLISHED; the
   Model sub-agent asks the user; the check runs anyway. Values go to run.json `input_facts.model_context` and to
   the check-history context.
8. **Correction links (10 Dec)**: an applied model_edit is linked to the latest check run of that model in the
   session (`run_links` correction: change number, file, new SHA-256); the recheck is linked with recheck_of.
   `/memory checks` shows both. Script execution, result schema and engineering verification stay separate;
   a recheck that passes is still "not verified".

## Verified behaviour before the change (main b7058c1)
* file_edit / change_set_apply asked only above edit.approval_* (100 deleted lines, > 20 % of >= 8 KiB,
  > 10 files); file_create, files_organize and shell writes never asked.
* The Model sub-agent could write only .py files (PyDyna guard): no model correction possible.
* Run limit: 3 script runs per user message (all script tools), checked before the prompt, reset each message.
  Check + recheck = 2 of 3.

## Tests
* New: tests/pydyna/test_t15a_mc_check_results.py (5), test_t15a_mc_identity.py (4),
  tests/test_mc4_model_approval.py (7), tests/pydyna/test_t15a_mc_correction.py (4),
  tests/pydyna/test_t15a_mc_check_memory.py (6). Fixture script tests/pydyna/mc_missing_material_script.py.
* Mutation checks (rule removed -> tests fail): bound-file rule (1), model approval in file_edit (3),
  model-tree rule of model_edit (1), broad catch of the history call (1).
* Adapted (they edit .k files and now answer yes, and assert the prompt): test_edit_tools, test_chat_changes,
  test_coder, test_commands (plain files for the no-prompt case), test_flexible_edit, test_folder_access,
  test_linux_specialist, tests/pydyna/test_pydyna_tools (tool inventory).
* Full suite (serverless, ansys-dyna-core 0.12.1, ansys-dpf-core/post installed): 1279 passed, 7 skipped.
  test_pydyna_t14h_reap failed once on timing (process reaping) and passed 3/3 alone.

## Limitations
* Not checked on Linux or with a live model yet (checklist below). The agent's behaviour (proposing,
  asking, rechecking) is tested at tool level with scripted calls, not with a real LLM.
* Engineering verification is always "not verified": no user verification step yet.
* A run whose script exits non-zero is not in the check history (after_run is called only for passed runs);
  its run folder and audit row are the evidence.
* Hashing the model for the identity happens before the approval prompt; on 1-8 GB models it takes time
  (files.model_timeout_seconds; then "incomplete"). T6 should cache it.
* model_edit needs the model path in the user's messages (absolute or ~ path).
* Program / release / variant labels are not asked or stored yet (D-MC6 needs the context step).
* MC4 treats copies of model files (cp a.k backup/) as model changes and asks.

## Linux checklist (user)
1. `python -m pytest -q` on the branch.
2. "Check /path/main.k for parts whose material is not defined." -> one run approval; FAILED check with file
   and line, NOT VERIFIED, Model identity line; deck unchanged.
3. "Fix them." -> diff prompt per change; answer n: nothing changes. Again, answer y: change listed, recheck
   PASSED with a new fingerprint; /undo restores the deck.
4. With `memory.enabled: true`: /memory checks /path/main.k lists both runs.
5. A small text edit of a .k file through the Linux agent asks; a .txt edit does not.
6. Context: put `model_context_patterns: ['/(?P<program>[^/]+)/(?P<release>R\d+)/']` (your real convention) under
   `pydyna:`; "Check /path/... for parts whose material is not defined, variant base": the "Model context" line
   names program and release (path) and variant (request); iteration NOT ESTABLISHED and the answer asks for it.
   With "release R07" on an R06 path: CONFLICT, asked, not recorded.
7. With memory on, after check -> fix -> recheck: `/memory checks /path/main.k` shows "correction #..." under the
   first run and "recheck of #1" under the second; engineering "not verified" on both.
8. Filesystem of `memory.user_root` (`stat -f -c %T ~/.champion/memory`): tell me the result (Stage B0, Q1).
