# S1.1 skill loader + pilot lsdyna.localize_includes - Linux acceptance (branch work/s1-skills)

User approval 1 Jan 2027. Not merged. Autonomy stays disabled. The F9/F10 Model instructions are unchanged;
they are removed only in a later, separately approved step. **Skill acceptance requires that the Model agent
called load_skill("lsdyna.localize_includes") before localization in the same session; a successful edit without
load_skill does not count.** Production files are never edited: the cases run on copies in $WORK.

## S0 setup (check-out, tests)
```bash
source /home/t0018k6/.ansa_meta_copilot/.venv/bin/activate
REPO=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion
S1_WT=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion-s1
PROD_DIR=/nobackup/people/t0018k6/script/Github_repo/LLM/model_for_test/componene_run/01_Input_files
F9=/nobackup/people/t0018k6/f9f10; WORK=$F9/work; CFG=$REPO/config/config_f9f10.yaml
AUDIT_DB=$F9/audit/champion_f9f10.db; DECK=PHASE4_V2_MASTER_MATERIAL_FILE_V2.key
EV=$F9/evidence_s1; mkdir -p $EV
cd $REPO && git fetch origin && (git worktree add $S1_WT origin/work/s1-skills 2>/dev/null || \
  (cd $S1_WT && git checkout --detach origin/work/s1-skills))
cd $S1_WT && git log --oneline -4 | tee $EV/s0_git.txt            # expect <docs>, 6b80723, 5263e2d, 2d9bce0
(cd $PROD_DIR && sha256sum * > $EV/s0_prod_before.sha256)
cd $S1_WT && PYTHONPATH=$S1_WT python -B -m pytest -q -p no:cacheprovider 2>&1 | tail -3 | tee $EV/s0_suite.txt
alias champs='cd $WORK && PYTHONPATH=$S1_WT champion --config $CFG chat --plain --level 1.2'
```
Expected: 0 failed (sandbox: 1607 passed, 7 skipped; Linux had 2 fewer sandbox skips before).

## S1 skill commands
```bash
cd $WORK && PYTHONPATH=$S1_WT champion --config $CFG skills list  | tee $EV/s1_list.txt
PYTHONPATH=$S1_WT champion --config $CFG skills check; echo "exit=$?" | tee -a $EV/s1_check.txt
PYTHONPATH=$S1_WT champion --config $CFG skills check >> $EV/s1_check.txt
```
Expected: `OK   lsdyna.localize_includes 0.1 (pilot) ... sha256=ed0185916b225d2e...`, `1 valid, 0 rejected`, exit=0.

## S2 all includes present (dry run, one approval, change, byte-identical undo)
```bash
rm -f $WORK/*; cp -p $PROD_DIR/* $WORK/; sha256sum $WORK/$DECK | tee $EV/s2_deck_before.sha256
script -q -c "PYTHONPATH=$S1_WT champion --config $CFG chat --plain --level 1.2" $EV/s2_chat.txt   # cd $WORK first
```
In the chat: 1) `list the include files of PHASE4_V2_MASTER_MATERIAL_FILE_V2.key`
2) `Edit that file and remove the path.` -> answer **y** to the one approval prompt
3) `/undo` -> confirm; 4) `/exit`.
```bash
python $S1_WT/docs/acceptance/scripts/s1_audit_check.py $AUDIT_DB present | tee $EV/s2_audit.txt
sha256sum $WORK/$DECK | tee $EV/s2_deck_after_undo.sha256                      # must equal s2_deck_before
grep -c "load_skill" $EV/s2_chat.txt; grep -n "PASSED - change #\|approve\|Approve" $EV/s2_chat.txt | head
```
PASS: `S1 CASE present PASS`; exactly one approval prompt in s2_chat.txt; the answer shows "PASSED - change #";
after /undo the deck SHA-256 equals s2_deck_before (byte-identical); the dry run (localize_includes with
dry_run) appears in the transcript after load_skill (a dry run writes no audit row - see limitations).

## S3 one include missing (BLOCKED, zero prompts, no change)
```bash
rm -f $WORK/*; cp -p $PROD_DIR/* $WORK/; rm $WORK/phase4_gissmo.key.asc
sha256sum $WORK/$DECK | tee $EV/s3_deck_before.sha256
script -q -c "PYTHONPATH=$S1_WT champion --config $CFG chat --plain --level 1.2" $EV/s3_chat.txt
```
Chat: `Edit PHASE4_V2_MASTER_MATERIAL_FILE_V2.key and remove the path.` then `/exit`.
```bash
python $S1_WT/docs/acceptance/scripts/s1_audit_check.py $AUDIT_DB missing | tee $EV/s3_audit.txt
sha256sum $WORK/$DECK | tee $EV/s3_deck_after.sha256                           # must equal s3_deck_before
```
PASS: `S1 CASE missing PASS`; no approval prompt; the answer reports "FAILED - nothing was changed" naming the
missing file; deck unchanged; no sed/awk/perl suggestion.

## S4 production unchanged, evidence pack
```bash
(cd $PROD_DIR && sha256sum -c $EV/s0_prod_before.sha256 | tail -3) | tee $EV/s4_prod_check.txt
cd $F9 && tar czf s1_r1.tgz evidence_s1 && sha256sum s1_r1.tgz
```
Upload s1_r1.tgz to /Users/t0018k6@inetpsa.com/f9f10_evidence/ and report its SHA-256.

## Known limitations (pilot)
* A successful localize_includes is audited as model_edit's file_edit rows (unchanged F9/F10 path); a dry run
  writes no audit row. The audit proves load_skill before the edit; the dry-run order comes from the transcript.
* The model may skip load_skill (it is an instruction, not a gate). Then S2/S3 FAIL as skill acceptance even if
  the edit is correct; report it, do not re-run until it passes by luck - record the count of attempts.
* Known duplicate file_edit audit rows (165/166 pattern) may appear; they do not affect these checks.
