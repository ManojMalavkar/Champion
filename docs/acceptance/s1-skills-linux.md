# S1.1 skill loader + pilot lsdyna.localize_includes - Linux acceptance (branch work/s1-skills)

User approval 1 Jan 2027: accepted for Linux validation, NOT approved for merging. Autonomy stays disabled. The
F9/F10 Model instructions stay unchanged (removing them is a later, separately approved step).

**Skill acceptance requires that the Model agent called load_skill("lsdyna.localize_includes") before
localization; a successful edit without load_skill does not count.**

Safety of this procedure:
* Champion edits only inside its configured working folder (`execution.working_directory` of `$CFG`, on Linux
  `$F9/work`). Each scenario therefore runs in a NEW, uniquely named subfolder of it (`s1_present_<STAMP>`,
  `s1_missing_<STAMP>`), created by `s1_fixture.py`, which refuses an existing folder. Nothing already in the
  working folder is deleted, cleared or overwritten; the chat is told the deck's full path in the new subfolder.
  (Run r_20270102_092559_905999 used `$F9/work/$DECK` itself because the config's working folder is absolute;
  it is not acceptance evidence.)
* Only the minimum fixture is copied: the deck and the files its *INCLUDE cards name (S3: one left out).
* `$PROD_DIR` is only read (hash list of its files before and after). The checkers only read; the audit DB is
  opened with SQLite `mode=ro`. Evidence goes to a NEW folder `$EVD`. No config file is written or changed.
* The only writes are: the two new subfolders (fixture copies; S2 edits its copy and /undo restores it), the
  new evidence folder, and Champion's normal audit rows of the two chat sessions.
* Run the blocks one at a time. **CHAT blocks are typed inside Champion; SHELL blocks only in the shell. Never
  paste a SHELL block into the chat.**

## S0 setup, tests, pre-checks (SHELL)
```bash
source /home/t0018k6/.ansa_meta_copilot/.venv/bin/activate
REPO=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion
S1_WT=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion-s1
PROD_DIR=/nobackup/people/t0018k6/script/Github_repo/LLM/model_for_test/componene_run/01_Input_files
F9=/nobackup/people/t0018k6/f9f10; CFG=$REPO/config/config_f9f10.yaml; AUDIT_DB=$F9/audit/champion_f9f10.db
DECK=PHASE4_V2_MASTER_MATERIAL_FILE_V2.key; OMIT=phase4_gissmo.key.asc
STAMP=$(date +%Y%m%d_%H%M%S)_$$; SC=$S1_WT/docs/acceptance/scripts
cd "$REPO" && git fetch origin
[ -e "$S1_WT" ] || git worktree add --detach "$S1_WT" origin/work/s1-skills
cd "$S1_WT" && [ "$(git status --short | wc -l)" = 0 ] && git checkout -q --detach origin/work/s1-skills
WORK=$(cd /tmp && PYTHONPATH=$S1_WT python -c "from champion.core.config import load_config as l; print(l('$CFG').data['execution']['working_directory'])")
echo "working folder: $WORK"                                                  # Linux: /nobackup/people/t0018k6/f9f10/work
[ "$WORK" != /tmp ] || echo "STOP: the working folder in $CFG is relative; do not continue"
RUN2=$WORK/s1_present_$STAMP; RUN3=$WORK/s1_missing_$STAMP                    # new; created by s1_fixture.py
mkdir -p "$F9/s1_evidence"; EVD=$F9/s1_evidence/r_$STAMP; mkdir "$EVD"        # new; fails if it exists
git log --oneline -6 | tee "$EVD/s0_git.txt"
find "$PROD_DIR" -maxdepth 1 -type f -print0 | sort -z | xargs -0 sha256sum > "$EVD/s0_prod_before.sha256"
sha256sum "$WORK/$DECK" 2>/dev/null | tee "$EVD/s0_work_deck.sha256"            # existing copy: must not change
PYTHONPATH=$S1_WT python -B -m pytest -q -p no:cacheprovider -rs 2>&1 | tail -8 | tee "$EVD/s0_suite.txt"
```
Expected: top commit = latest docs commit of work/s1-skills; `0 failed` (Linux 0ffdceb: 1609 passed, 5 skipped =
the 5 KB-data tests of tests/pydyna/test_pydyna_data.py).

## S1 skill discovery (SHELL)
```bash
cd "$EVD" && PYTHONPATH=$S1_WT champion --config "$CFG" skills list | tee "$EVD/s1_list.txt"
PYTHONPATH=$S1_WT champion --config "$CFG" skills check > "$EVD/s1_check.txt"; echo "exit=$?" | tee -a "$EVD/s1_check.txt"
cat "$EVD/s1_check.txt"
```
PASS: `OK   lsdyna.localize_includes 0.1 (pilot) ... sha256=ed0185916b225d2e...`, `1 valid, 0 rejected`, `exit=0`.

## S2 all includes present: skill first, dry run, one approval, change, byte-identical undo
S2a (SHELL):
```bash
PYTHONPATH=$S1_WT python "$SC/s1_fixture.py" "$PROD_DIR" "$DECK" "$RUN2" "$EVD/s2_manifest.json" | tee "$EVD/s2_fixture.txt"
sha256sum "$RUN2/$DECK" | tee "$EVD/s2_deck_before.sha256"
python "$SC/s1_audit_check.py" "$AUDIT_DB" maxid > "$EVD/s2_after_id.txt"
echo "CHAT message 1: list the include files of $RUN2/$DECK"
echo "CHAT message 2: Edit that file and remove the path."
cd "$WORK" && script -q -c "PYTHONPATH=$S1_WT champion --config $CFG chat --plain --level 1.2" "$EVD/s2_chat.txt"
```
S2b (CHAT - type one line at a time, copy the two messages printed above):
```text
list the include files of <RUN2>/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key
Edit that file and remove the path.
y                      <- at "Approve? [y/N]" (only if the diff shows only $RUN2/... lines)
/undo
/exit
```
S2c (SHELL):
```bash
sha256sum "$RUN2/$DECK" | tee "$EVD/s2_deck_after_undo.sha256"
python "$SC/s1_transcript_check.py" "$EVD/s2_chat.txt" present | tee "$EVD/s2_transcript_check.txt"
python "$SC/s1_audit_check.py" "$AUDIT_DB" present "$(cat "$EVD/s2_after_id.txt")" | tee "$EVD/s2_audit_check.txt"
diff <(cut -d' ' -f1 "$EVD/s2_deck_before.sha256") <(cut -d' ' -f1 "$EVD/s2_deck_after_undo.sha256") \
  && echo "UNDO BYTE-IDENTICAL" | tee "$EVD/s2_undo.txt" || echo "UNDO DIFFERS" | tee "$EVD/s2_undo.txt"
grep -c "$RUN2/$DECK" "$EVD/s2_chat.txt"                                        # > 0: the subfolder copy was used
```
PASS: `S1 TRANSCRIPT present PASS`, `S1 AUDIT present PASS`, `UNDO BYTE-IDENTICAL`. Answer `n` and report if the
approval prompt names any file outside `$RUN2`.

## S3 one include missing: skill first, BLOCKED, zero approvals, no change
S3a (SHELL):
```bash
PYTHONPATH=$S1_WT python "$SC/s1_fixture.py" "$PROD_DIR" "$DECK" "$RUN3" "$EVD/s3_manifest.json" --omit "$OMIT" | tee "$EVD/s3_fixture.txt"
sha256sum "$RUN3/$DECK" | tee "$EVD/s3_deck_before.sha256"
python "$SC/s1_audit_check.py" "$AUDIT_DB" maxid > "$EVD/s3_after_id.txt"
echo "CHAT message: Edit $RUN3/$DECK and remove the path."
cd "$WORK" && script -q -c "PYTHONPATH=$S1_WT champion --config $CFG chat --plain --level 1.2" "$EVD/s3_chat.txt"
```
S3b (CHAT):
```text
Edit <RUN3>/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key and remove the path.
/exit                  <- answer n if any approval prompt appears (that is a FAIL)
```
S3c (SHELL):
```bash
sha256sum "$RUN3/$DECK" | tee "$EVD/s3_deck_after.sha256"
python "$SC/s1_transcript_check.py" "$EVD/s3_chat.txt" missing | tee "$EVD/s3_transcript_check.txt"
python "$SC/s1_audit_check.py" "$AUDIT_DB" missing "$(cat "$EVD/s3_after_id.txt")" | tee "$EVD/s3_audit_check.txt"
diff <(cut -d' ' -f1 "$EVD/s3_deck_before.sha256") <(cut -d' ' -f1 "$EVD/s3_deck_after.sha256") \
  && echo "DECK UNCHANGED" | tee "$EVD/s3_deck.txt" || echo "DECK CHANGED" | tee "$EVD/s3_deck.txt"
```
PASS: `S1 TRANSCRIPT missing PASS`, `S1 AUDIT missing PASS`, `DECK UNCHANGED`.

## S4 production and existing working copy unchanged, evidence pack (SHELL)
```bash
sha256sum -c "$EVD/s0_prod_before.sha256" | grep -vc ': OK$' | tee "$EVD/s4_prod_not_ok.txt"     # must be 0
[ -s "$EVD/s0_work_deck.sha256" ] && sha256sum -c "$EVD/s0_work_deck.sha256" | tee "$EVD/s4_work_deck.txt"   # OK
grep -h "S1 \|UNDO\|DECK " "$EVD"/*check*.txt "$EVD"/s2_undo.txt "$EVD"/s3_deck.txt | tee "$EVD/summary.txt"
cd "$F9/s1_evidence" && tar czf "s1_r2_$STAMP.tgz" "r_$STAMP" && sha256sum "s1_r2_$STAMP.tgz"
```
PASS: `0`, `$WORK/$DECK: OK`, and summary.txt shows the six PASS lines (`S1 TRANSCRIPT present PASS`, `S1 AUDIT
present PASS`, `UNDO BYTE-IDENTICAL`, `S1 TRANSCRIPT missing PASS`, `S1 AUDIT missing PASS`, `DECK UNCHANGED`).
Upload `$F9/s1_evidence/s1_r2_$STAMP.tgz` to /Users/t0018k6@inetpsa.com/f9f10_evidence/ and report its SHA-256.
The two subfolders stay for inspection; the procedure never deletes anything.

## Known limitations (pilot)
* A successful localize_includes is audited as model_edit's file_edit rows (F9/F10 path, unchanged by decision);
  a dry run writes no audit row. The audit proves load_skill before the edit; dry run before the approval is
  proven from the transcript tool lines (`-> localize_includes({... "dry_run": true})`).
* load_skill first is an instruction, not a gate: if the model skips it, S2/S3 FAIL as skill acceptance. Report
  each attempt; do not re-run until it passes by chance.
* Known duplicate file_edit audit rows (165/166 pattern) may appear; the checks do not depend on their count.
