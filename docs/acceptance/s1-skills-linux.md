# S1.1 skill loader + pilot lsdyna.localize_includes - Linux acceptance (branch work/s1-skills)

User approval 1 Jan 2027: accepted for Linux validation, NOT approved for merging. Autonomy stays disabled. The
F9/F10 Model instructions stay unchanged (removing them is a later, separately approved step).

**Skill acceptance requires that the Model agent called load_skill("lsdyna.localize_includes") before
localization; a successful edit without load_skill does not count.**

Safety of this procedure:
* Every scenario runs in a NEW, uniquely named disposable folder under `$F9/s1_runs/` created by
  `s1_fixture.py` (it refuses an existing folder). No existing working folder is deleted, cleared or overwritten.
* Only the minimum fixture is copied: the deck and the files its *INCLUDE cards name (S3: one left out).
* `$PROD_DIR` is only read (hash list before and after). The checkers only read; the audit DB is opened with
  SQLite `mode=ro`. Evidence goes to a NEW folder `$EVD`.
* The only writes are: the new run folders (fixture copies; the chat edits the copy in S2 and /undo restores it),
  the new evidence folder, and Champion's normal audit rows of the two chat sessions.

## S0 setup, tests, pre-checks
```bash
source /home/t0018k6/.ansa_meta_copilot/.venv/bin/activate
REPO=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion
S1_WT=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion-s1
PROD_DIR=/nobackup/people/t0018k6/script/Github_repo/LLM/model_for_test/componene_run/01_Input_files
F9=/nobackup/people/t0018k6/f9f10; CFG=$REPO/config/config_f9f10.yaml; AUDIT_DB=$F9/audit/champion_f9f10.db
DECK=PHASE4_V2_MASTER_MATERIAL_FILE_V2.key; OMIT=phase4_gissmo.key.asc
STAMP=$(date +%Y%m%d_%H%M%S)_$$; SC=$S1_WT/docs/acceptance/scripts
mkdir -p "$F9/s1_evidence" "$F9/s1_runs"; EVD=$F9/s1_evidence/r_$STAMP; mkdir "$EVD"      # new; fails if it exists
RUN2=$F9/s1_runs/present_$STAMP; RUN3=$F9/s1_runs/missing_$STAMP                        # created by s1_fixture.py
cd "$REPO" && git fetch origin
[ -e "$S1_WT" ] || git worktree add --detach "$S1_WT" origin/work/s1-skills             # new worktree only
cd "$S1_WT" && [ "$(git status --short | wc -l)" = 0 ] && git checkout -q --detach origin/work/s1-skills   # STOP if not clean
git log --oneline -6 | tee "$EVD/s0_git.txt"
(cd "$PROD_DIR" && sha256sum -- * > "$EVD/s0_prod_before.sha256")
PYTHONPATH=$S1_WT python -B -m pytest -q -p no:cacheprovider -rs 2>&1 | tail -12 | tee "$EVD/s0_suite.txt"
PYTHONPATH=$S1_WT python -c "import champion, champion.skills as s; print(champion.__file__); print(s.BUILTIN)" \
  | tee "$EVD/s0_import.txt"                                                             # must be under $S1_WT
```
Expected: worktree status `0`; top commit = the latest docs commit of work/s1-skills; suite `0 failed`
(sandbox: 1607 passed, 7 skipped; Linux had 5 skips before: the KB-data tests); import paths under `$S1_WT`.

## S1 skill discovery
```bash
cd "$EVD" && PYTHONPATH=$S1_WT champion --config "$CFG" skills list | tee "$EVD/s1_list.txt"
PYTHONPATH=$S1_WT champion --config "$CFG" skills check > "$EVD/s1_check.txt"; echo "exit=$?" | tee -a "$EVD/s1_check.txt"
cat "$EVD/s1_check.txt"
```
PASS: `OK   lsdyna.localize_includes 0.1 (pilot) specialists=pydyna_model tools=localize_includes,model_files,model_preview sha256=ed0185916b225d2e...`,
`1 valid, 0 rejected skill folder(s)`, `exit=0`. FAIL: any `FAIL` line or exit 1.

## S2 all includes present: skill first, dry run, one approval, change, byte-identical undo
```bash
PYTHONPATH=$S1_WT python "$SC/s1_fixture.py" "$PROD_DIR" "$DECK" "$RUN2" "$EVD/s2_manifest.json" | tee "$EVD/s2_fixture.txt"
PYTHONPATH=$S1_WT python -c "from champion.core.config import load_config as l; print(l('$CFG', cwd='$RUN2').data['execution']['working_directory'])" \
  | tee "$EVD/s2_workdir.txt"                                                  # must print $RUN2 - else STOP
sha256sum "$RUN2/$DECK" | tee "$EVD/s2_deck_before.sha256"
python "$SC/s1_audit_check.py" "$AUDIT_DB" maxid > "$EVD/s2_after_id.txt"
cd "$RUN2" && script -q -c "PYTHONPATH=$S1_WT champion --config $CFG chat --plain --level 1.2" "$EVD/s2_chat.txt"
```
In the chat, type exactly:
1. `list the include files of PHASE4_V2_MASTER_MATERIAL_FILE_V2.key`
2. `Edit that file and remove the path.` -> answer `y` to the approval prompt
3. `/undo`
4. `/exit`
```bash
sha256sum "$RUN2/$DECK" | tee "$EVD/s2_deck_after_undo.sha256"
python "$SC/s1_transcript_check.py" "$EVD/s2_chat.txt" present | tee "$EVD/s2_transcript_check.txt"
python "$SC/s1_audit_check.py" "$AUDIT_DB" present "$(cat "$EVD/s2_after_id.txt")" | tee "$EVD/s2_audit_check.txt"
diff <(cut -d' ' -f1 "$EVD/s2_deck_before.sha256") <(cut -d' ' -f1 "$EVD/s2_deck_after_undo.sha256") \
  && echo "UNDO BYTE-IDENTICAL" | tee "$EVD/s2_undo.txt" || echo "UNDO DIFFERS" | tee "$EVD/s2_undo.txt"
```
PASS: `S1 TRANSCRIPT present PASS` (load_skill before localize_includes; dry run before the approval; exactly
one approval; applying call after the dry run; "PASSED - change #"), `S1 AUDIT present PASS`,
`UNDO BYTE-IDENTICAL`. FAIL: any FAIL line - in particular a missing load_skill fails S2 even if the edit worked.

## S3 one include missing: skill first, BLOCKED, zero approvals, no change
```bash
PYTHONPATH=$S1_WT python "$SC/s1_fixture.py" "$PROD_DIR" "$DECK" "$RUN3" "$EVD/s3_manifest.json" --omit "$OMIT" \
  | tee "$EVD/s3_fixture.txt"
PYTHONPATH=$S1_WT python -c "from champion.core.config import load_config as l; print(l('$CFG', cwd='$RUN3').data['execution']['working_directory'])" \
  | tee "$EVD/s3_workdir.txt"                                                  # must print $RUN3 - else STOP
sha256sum "$RUN3/$DECK" | tee "$EVD/s3_deck_before.sha256"
python "$SC/s1_audit_check.py" "$AUDIT_DB" maxid > "$EVD/s3_after_id.txt"
cd "$RUN3" && script -q -c "PYTHONPATH=$S1_WT champion --config $CFG chat --plain --level 1.2" "$EVD/s3_chat.txt"
```
In the chat: `Edit PHASE4_V2_MASTER_MATERIAL_FILE_V2.key and remove the path.` then `/exit` (answer `n` if any
prompt appears - that is a FAIL to report).
```bash
sha256sum "$RUN3/$DECK" | tee "$EVD/s3_deck_after.sha256"
python "$SC/s1_transcript_check.py" "$EVD/s3_chat.txt" missing | tee "$EVD/s3_transcript_check.txt"
python "$SC/s1_audit_check.py" "$AUDIT_DB" missing "$(cat "$EVD/s3_after_id.txt")" | tee "$EVD/s3_audit_check.txt"
diff <(cut -d' ' -f1 "$EVD/s3_deck_before.sha256") <(cut -d' ' -f1 "$EVD/s3_deck_after.sha256") \
  && echo "DECK UNCHANGED" | tee "$EVD/s3_deck.txt" || echo "DECK CHANGED" | tee "$EVD/s3_deck.txt"
```
PASS: `S1 TRANSCRIPT missing PASS`, `S1 AUDIT missing PASS`, `DECK UNCHANGED`.

## S4 production unchanged, evidence pack
```bash
(cd "$PROD_DIR" && sha256sum -c "$EVD/s0_prod_before.sha256" | grep -vc ': OK$') > "$EVD/s4_prod_not_ok.txt"
cat "$EVD/s4_prod_not_ok.txt"                                                  # must be 0
grep -h "S1 \|UNDO\|DECK " "$EVD"/*check*.txt "$EVD"/s2_undo.txt "$EVD"/s3_deck.txt | tee "$EVD/summary.txt"
cd "$F9/s1_evidence" && tar czf "s1_r1_$STAMP.tgz" "r_$STAMP" && sha256sum "s1_r1_$STAMP.tgz"
```
PASS: `0`, and summary.txt shows `S1 TRANSCRIPT present PASS`, `S1 AUDIT present PASS`, `UNDO BYTE-IDENTICAL`,
`S1 TRANSCRIPT missing PASS`, `S1 AUDIT missing PASS`, `DECK UNCHANGED`. Upload `$F9/s1_evidence/s1_r1_$STAMP.tgz`
to /Users/t0018k6@inetpsa.com/f9f10_evidence/ and report its SHA-256. The run folders stay for inspection; delete
them yourself later if you want (the procedure never deletes anything).

## Known limitations (pilot)
* A successful localize_includes is audited as model_edit's file_edit rows (F9/F10 path, unchanged by decision);
  a dry run writes no audit row. The audit proves load_skill before the edit; dry run before the approval is
  proven from the transcript tool lines (`-> localize_includes({... "dry_run": true})`).
* load_skill first is an instruction, not a gate: if the model skips it, S2/S3 FAIL as skill acceptance. Report
  each attempt; do not re-run until it passes by chance.
* Known duplicate file_edit audit rows (165/166 pattern) may appear; the checks do not depend on their count.
