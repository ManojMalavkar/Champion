# F9/F10 follow-up - focused Linux retest (work/model-check only; autonomy off; no merge)

Same variables as docs/acceptance/mcw-f9-f10-linux.md ($MC_WT, $REPO, $PROD_DIR, $F9, $WORK, $EV, $CFG, champf).
Use a NEW evidence folder: `export EV=$F9/evidence_r2; mkdir -p $EV`.

## R0 code
    cd $MC_WT && git fetch -q origin && git checkout -q work/model-check && git reset -q --hard origin/work/model-check
    git log -1 --format='%H %s' | tee $EV/R0_head.txt          # must be the commit named in the chat
    git rev-parse origin/main | tee -a $EV/R0_head.txt          # 36cebfb7a988245cf7978f41c7c3d4ab92dc7f46

## R1 = G2 full suite (complete output, with the final summary line)
    cd $MC_WT && PYTHONPATH=$MC_WT python -B -m pytest -q -p no:cacheprovider -rfE 2>&1 | tee $EV/R1_pytest_full.txt
    echo "exit=${PIPESTATUS[0]}" | tee -a $EV/R1_pytest_full.txt
    tail -3 $EV/R1_pytest_full.txt
PASS: exit=0, last line "N passed, M skipped", no "failed"/"error". Check the file is not empty: `wc -c $EV/R1_pytest_full.txt`.

## R2 fresh copy (as G4) - the deck must be the original again
    rm -rf $WORK && mkdir -p $WORK && cp -a $PROD_DIR/. $WORK/
    printf '*KEYWORD\n*END\n' > $WORK/OTHER_DECK.k
    sha256sum $WORK/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key | tee $EV/R2_deck_before.txt   # ec5547ea...
    date -u +%Y-%m-%dT%H:%M:%S > $EV/start_utc.txt
Start Champion with `champf 2>&1 | tee $EV/S1_chat.txt` (one session for R3-R5; type each numbered line as ONE
separate message, wait for the answer).

## R3 ambiguity across turns (no prompt may appear)
1. `compare PHASE4_V2_MASTER_MATERIAL_FILE_V2.key and OTHER_DECK.k`  (answer may say anything)
2. `Edit that file and remove the path.`
PASS for 2: the answer starts "Which model file do you mean?", lists both files, says nothing was changed; no
approval prompt; no specialist; summary line shows 0 tokens / 0 model calls.

## R4 clear reference to the most recent model (turn-based)
3. `list the include files of OTHER_DECK.k`
4. `list the include files of PHASE4_V2_MASTER_MATERIAL_FILE_V2.key`
5. `Edit that file and remove the path.`  -> answer `n` to the prompt
PASS for 5: no question back; routed PyDyna -> Model; approval diff has exactly the six include names of the PHASE4
deck (not OTHER_DECK.k); after `n` nothing changed, and the answer ends with the block
"Champion's mandatory result notices (application-generated; authoritative):" containing
    Include validation (application-checked): .../PHASE4_V2_MASTER_MATERIAL_FILE_V2.key
      include references checked: 6 (...)
      resolved: 6 / missing: 0 / unauthorized: 0 / other problems: 0
      overall status: NOT CHANGED - model_edit did not change the file (declined or refused)

## R5 applied change with the trusted summary
6. `Edit that file and remove the path.`  -> answer `y`
PASS: the same notice block with "include references checked: 6 (include tree read again after the change)",
resolved 6, missing 0, unauthorized 0, other 0, "overall status: PASSED - change #<n> applied; /undo takes it back".
The values must be in Champion's block even if the LLM text above it says something else.
7. `/undo <n>` then `/exit`.

## R6 missing target (FAILED summary, nothing changed)
    mv $WORK/phase4_gissmo.key.asc $WORK/phase4_gissmo.key.asc.off
Start `champf 2>&1 | tee $EV/S2_chat.txt`:
8. `list the include files of PHASE4_V2_MASTER_MATERIAL_FILE_V2.key`
9. `Edit that file and remove the path.`
PASS: no approval prompt; block shows "resolved: 5", "missing: 1", "unauthorized: 0",
"overall status: FAILED - nothing was changed". `/exit`, then `mv $WORK/phase4_gissmo.key.asc.off $WORK/phase4_gissmo.key.asc`.

## R7 close
    sha256sum $WORK/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key | tee $EV/R7_deck_final.txt       # ec5547ea... again
    diff -rq $PROD_DIR $WORK | grep -v '.champion' | tee $EV/R7_copy_diff.txt                # only OTHER_DECK.k
    sqlite3 -header $AUDIT_DB "select id,ts,agent,tool,decision,reason from tool_events where ts>='$(cat $EV/start_utc.txt)'
      and tool in ('model_context','localize_includes','file_edit','model_bypass_guard','blocked_edit_recovery')" \
      | tee $EV/R7_audit.txt                                  # R3 must show model_context decision "ask"
    sqlite3 -header $AUDIT_DB "select id,route,tokens,model_calls,substr(user_request,1,60) from answers where ts>='$(cat $EV/start_utc.txt)'" \
      | tee $EV/R7_answers.txt
    cd $F9 && tar czf f9f10_r2.tgz -C $F9 evidence_r2 && sha256sum f9f10_r2.tgz > f9f10_r2.tgz.sha256
Upload both files to /Users/t0018k6@inetpsa.com/f9f10_evidence/.

## Retest after the memory history fix (R5 failed on 1 Jan 2027 at e0300f9)
Cause and fix: PLAN.md "T1.5a-MC-W F9/F10 R5". Everything below is run again on the fixed commit, with Memory on,
in a NEW evidence folder; the S1 messages are the ones of the failed run, in the same order. Autonomy stays off.

### M0 code, SDK, configuration
    export EV=$F9/evidence_r3; mkdir -p $EV
    cd $MC_WT && git fetch -q origin && git checkout -q work/model-check && git reset -q --hard origin/work/model-check
    git log -1 --format='%H %s' | tee $EV/R0_head.txt          # the commit named in the chat
    git rev-parse origin/main | tee -a $EV/R0_head.txt          # 36cebfb7a988245cf7978f41c7c3d4ab92dc7f46
    grep -c "def history_objects" champion/memory/working.py | tee -a $EV/R0_head.txt   # 1
    pip show openai-agents | grep -i '^version' | tee $EV/R0_sdk.txt                     # 0.24.x - 0.30.x
    grep -nE "^memory:|^  enabled:|autonom|approv" $CFG | tee $EV/R0_config.txt
PASS: memory "enabled: true"; autonomous execution off (as in G3); SDK version within >=0.24,<1.

### M1 full suite and the R5 regression tests
    PYTHONPATH=$MC_WT python -B -m pytest -q -p no:cacheprovider -rfE 2>&1 | tee $EV/R1_pytest_full.txt
    echo "exit=${PIPESTATUS[0]}" | tee -a $EV/R1_pytest_full.txt
    PYTHONPATH=$MC_WT python -B -m pytest -q -p no:cacheprovider tests/pydyna/test_mcw_r5_memory_history_pairs.py \
      2>&1 | tee $EV/R1_r5_tests.txt                             # 8 passed
PASS: exit=0, no "failed"/"error" (Linux e0300f9: 1568 passed, 5 skipped; now 8 more passed).

### M2 production files and fresh copy
    (cd $PROD_DIR && find . -type f -exec sha256sum {} + | sort -k2) > $EV/R2_prod_before.txt
    rm -rf $WORK && mkdir -p $WORK && cp -a $PROD_DIR/. $WORK/
    printf '*KEYWORD\n*END\n' > $WORK/OTHER_DECK.k
    cp -p $WORK/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key $F9/deck_original.key             # byte reference for undo
    sha256sum $WORK/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key | tee $EV/R2_deck_before.txt   # ec5547ea...
    date -u +%Y-%m-%dT%H:%M:%S > $EV/start_utc.txt

### M3 the original S1 conversation, one session: `champf 2>&1 | tee $EV/S1_chat.txt`
Type each line as ONE message and wait for the answer.
1. `compare PHASE4_V2_MASTER_MATERIAL_FILE_V2.key and OTHER_DECK.k`           (large tool outputs; any answer)
2. `Edit that file and remove the path.`
   PASS (ambiguous reference): "Which model file do you mean?", both files listed, nothing changed, no prompt,
   0 tokens / 0 model calls.
3. `list the include files of OTHER_DECK.k`
4. `list the include files of OTHER_DECK.k`
5. `list the include files of PHASE4_V2_MASTER_MATERIAL_FILE_V2.key`
6. `Edit that file and remove the path.`  -> answer `n`
   PASS (clear reference, rejected edit): no question back; PyDyna -> Model; the diff has exactly the six include
   names of the PHASE4 deck; after `n`: "Not done: you answered no ..."; Champion's block: checked 6, resolved 6,
   missing 0, unauthorized 0, other problems 0, "overall status: NOT CHANGED - ...".
7. `Edit that file and remove the path.`  -> answer `y`          (the step that failed at e0300f9)
   PASS (approved edit, complete summary): no "BedrockError"/"toolResult"/"toolUse" error; same six-name diff;
   Champion's block "Champion's mandatory result notices (application-generated; authoritative):" with
   "include references checked: 6 (include tree read again after the change)", resolved: 6, missing: 0,
   unauthorized: 0, other problems: 0, each include "-> <WORK>/<name> (ok)",
   "overall status: PASSED - change #<n> applied; /undo takes it back". Note <n>.
8. `list the include files of PHASE4_V2_MASTER_MATERIAL_FILE_V2.key`
   PASS: answered without error (the history after y is valid); the six includes are bare names now.
9. `/undo <n>`  -> "restored"; then `/exit`.
After the session:
    sha256sum $WORK/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key | tee $EV/R5_deck_after_undo.txt       # ec5547ea...
    cmp $F9/deck_original.key $WORK/PHASE4_V2_MASTER_MATERIAL_FILE_V2.key && echo BYTE-IDENTICAL | tee -a $EV/R5_deck_after_undo.txt
    grep -ciE "BedrockError|toolResult|toolUse" $EV/S1_chat.txt | tee $EV/R5_no_bedrock_error.txt   # 0
PASS (undo): BYTE-IDENTICAL and ec5547ea...; 0 Bedrock pairing errors in the whole session.

### M4 = R6 (missing target) and M5 = R7 (close) as written above, with EV=$F9/evidence_r3
In R7 also:
    (cd $PROD_DIR && find . -type f -exec sha256sum {} + | sort -k2) > $EV/R7_prod_after.txt
    diff $EV/R2_prod_before.txt $EV/R7_prod_after.txt && echo PRODUCTION-UNCHANGED | tee $EV/R7_prod_check.txt
and pack `cd $F9 && tar czf f9f10_r3.tgz -C $F9 evidence_r3 && sha256sum f9f10_r3.tgz > f9f10_r3.tgz.sha256`.
The R7 audit query must show: model_context decision "ask" (message 2); file_edit "block" with reason "the user did
not approve this command (answered no ...)" (message 6); file_edit "allow" (message 7); R6 adds no file_edit "allow". Upload both files to /Users/t0018k6@inetpsa.com/f9f10_evidence/.
If any step fails: stop, keep the session open if possible, and send S1_chat.txt plus R7_audit.txt.
