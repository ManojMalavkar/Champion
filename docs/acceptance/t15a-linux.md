# T1.5a final Linux acceptance (step 16)

Autonomy stays off (`execution.scripts.autonomous: false`) for every check below. Only after all of them pass
does the user switch it on in their own config (AC11). Run in the venv:

```bash
source /home/t0018k6/.ansa_meta_copilot/.venv/bin/activate
export CHAMPION_REPO=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion
cd $CHAMPION_REPO && git pull --ff-only && git log -1 --format=%h
export CONFIG=$CHAMPION_REPO/config/config.yaml
export WORK=/nobackup/people/t0018k6/t15a_work && mkdir -p $WORK
```

## L1 Suite

```bash
cd $CHAMPION_REPO && python3 -m pytest -q 2>&1 | tail -3
```

Pass: no failure; `ls -d ~/.champion/pydyna/library` shows no entries from the test run.

## L2 Library, acceptance, reuse (chat: `cd $WORK; champion --config $CONFIG chat --plain --level 1.2`)

1. `/access add <your model folder> read`, then ask Q1 (materials of a deck). Approve with `y`.
   Pass: the status block has `Script library: <id> <sha8>: GENERATED, STATIC_CHECKED, EXECUTION_PASSED;
   engineering NOT VERIFIED; NOT ACCEPTED`, `Sandbox test: NOT PERFORMED (...)`, `Reference values: NONE (...)`,
   `File reads logged: N file(s) (partial ...)`.
2. `/library` lists it. `/accept <id> <sha8>` answers `Accepted ... it does not mean its results are
   engineering-correct`. `/library <id>` shows `1 acceptance(s)`.
3. `/new`, ask the same question again. Pass: the Model calls `library_search` and `library_use` (or runs the
   existing file), a prompt still appears, and the status block shows `ACCEPTED by <you>`.
4. Change one comment in the script with an editor, ask again. Pass: a new SHA, `NOT ACCEPTED`.
5. Tamper check (shell): `python3 - <<'EOF'` that appends a byte to one `~/.champion/pydyna/library/entries/*/*.json`,
   then `/library`. Pass: that version shows `TAMPERED`; `/accept` refuses it.

## L3 Trial run on a Champion test deck

Ask: `Write Champion's test deck materials_v1 and run model_extract_materials.py on it` (approve the writes and the run).
Pass: `Sandbox test: PASSED on materials_v1 ... materials: 4/4 exact`; the library state gets `TESTED`, never
`ENGINEERING_VERIFIED`.

## L4 Reference deck (optional, needs your reference deck and its documented values)

Write a manifest JSON (name, provenance, tolerance, fingerprint from a run's `run.json`
`input_facts.model_identity.fingerprint`, expected) and list it in `pydyna.reference_models`.
Pass: a run on that deck shows `Reference values: MATCHED on <name> (<provenance>; tolerance ...)` and a
method-level verification record; any mismatch shows `DIFFERENT` and gives no verification.

## L5 DPF computed paths (U2)

Write a PyDPF script whose `DataSources` path is computed (`os.environ[...] + "/d3plot"`) and ask to run it.
Pass: `not run: ... computed result-file path ... an approval cannot allow this`, before any prompt.

## L6 Reviewer refusal diagnostics (CR-24.13)

Any `Not run:` result shows its first line in the tool line, and the audit row has decision `block` and the reason:
`sqlite3 -readonly $CHAMPION_REPO/champion.db "SELECT tool, decision, substr(reason,1,120) FROM tool_events WHERE reason LIKE 'Not run:%' ORDER BY id DESC LIMIT 5"`.

## L7 Earlier acceptance items still open on Linux

AC9 (node question on the 302 MiB deck, from result.json with the status block; with autonomy off it asks once),
AC10 (grants: session grants end with the chat; an expired `until` grant fails closed; `/access list`).

## L8 AC11 - only after L1-L7 pass

Set `execution.scripts.autonomous: true` in your own config, rerun L2.1: no prompt, audit decision `auto`,
run.json `authorization.decision: auto`. DPF runs still ask (U1).
