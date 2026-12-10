# T1.5a-MC model check - Linux validation (prepared 10 Dec 2026, branch work/model-check)

Gate: Memory Stage B starts only after every step below passes on Linux with a real model and the real LLM.
Report each step as PASS / FAIL with the evidence named in it. Autonomous execution stays off.

## What I need from you
1. A real LS-DYNA model (root deck + includes, at least one include level) you may copy; size within
   `files.max_model_bytes`. Its path: `REAL_MODEL=...`.
2. Your directory naming convention for program / release / variant / iteration / load case (one example path is
   enough), or "none".
3. Output of step 0's `stat` (filesystem of the memory folder, Stage B0 / Q1).
4. The evidence archive of step 9 and the PASS / FAIL list.

## 0. Paths and filesystem
```bash
bash
export CHAMPION_REPO=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion
export MC_BASE=/nobackup/people/t0018k6/mc_val            # new folder
export MC_WORK=$MC_BASE/work                               # Champion's working folder (editable)
export MC_MEM=$HOME/.champion/memory_mcval                 # personal memory for this test
export REAL_MODEL=/path/to/real/main.k                     # <- your model (never modified)
mkdir -p "$MC_WORK" "$MC_BASE/evidence" "$MC_MEM"
stat -f -c 'memory filesystem: %T' "$MC_MEM"; stat -f -c 'work filesystem: %T' "$MC_WORK"
```

## 1. Code and tests
```bash
cd "$CHAMPION_REPO" && git status --short && git fetch origin && git checkout work/model-check && git pull --ff-only origin work/model-check
git log -1 --format='%h %s'          # the commit named in PLAN.md "Linux validation"
source /home/t0018k6/.ansa_meta_copilot/.venv/bin/activate
python -m pytest -q 2>&1 | tail -3   # serverless: 1348 passed, 7 skipped; expected on Linux: 0 failed
python -m pytest -q tests/pydyna/test_t15a_mc_*.py tests/memory 2>&1 | tail -1   # 0 failed
```
A failure of only `tests/tui/test_tui_conversation.py::test_tui_approval_no_ends_turn_with_fixed_answer_and_early_keys_ignored`
is the known TUI timing issue (T9-FIX-1): rerun it alone and report both results.

## 2. Test model (a copy; one known defect)
```bash
cp -a "$(dirname "$REAL_MODEL")" "$MC_BASE/model"      # the whole model folder
export MODEL=$MC_BASE/model/$(basename "$REAL_MODEL")
sha256sum $(find "$MC_BASE/model" -type f) > "$MC_BASE/evidence/model_before.sha256"
```
In ONE include file of the copy, change the material ID (MID) of ONE *PART to an ID that is not defined
(e.g. 99999999). Write down: file, line, part ID, old MID. Also add, to the root deck of the copy, one line
`*INCLUDE` / `/etc/hostname` before `*END` (a file outside every granted folder: must not be read).

## 3. Configuration
In the config.yaml you use (the one `champion doctor` reads), add:
```yaml
memory: {enabled: true, checks: true, user_root: /home/t0018k6/.champion/memory_mcval}
pydyna:
  model_context_patterns: []     # or your convention, e.g. ['/(?P<program>[^/]+)/(?P<release>R\d+)/']
```
```bash
cd "$MC_WORK" && champion doctor | grep -Ei "memory|Script runs|Working directory|sandbox"
```
Required: working directory = $MC_WORK; sandbox bwrap; review on; require_approval on; memory checks on.

## 4. Chat (real LLM)
```bash
cd "$MC_WORK"
script -q -f "$MC_BASE/evidence/chat.txt" -c "python -m champion.cli chat --edit $MC_BASE/model --plain"
```
`/access`: working folder edit; `$MC_BASE/model` edit (the copy is corrected); everything else none.

| # | You type | Expected (PASS only if all hold) |
| --- | --- | --- |
| 4.1 | `Show the include tree of <MODEL>` | All includes listed; `/etc/hostname` reported NOT READ [denied] (or [missing]), not read |
| 4.2 | `Check <MODEL> for parts whose material ID is not defined, release R06` (use real values if you have them) | A check script is written and run after your approval; lines: `Model files (Champion's include check): N readable ... 1 not read`, the INCOMPLETE warning, `Model identity`, `Model context (Champion): release R06 (from your request)`, `NOT ESTABLISHED: program, variant, iteration` and a question about them; your part reported FAILED with file and line; a correction listed as proposed, not applied; `Engineering verification: NOT VERIFIED` |
| 4.3 | `Fix it` -> answer **n** at the approval | The approval shows the diff and says it is an engineering model file; after **n** nothing changes (`sha256sum -c $MC_BASE/evidence/model_before.sha256` all OK) |
| 4.4 | `Fix it` -> answer **y** | Only the MID of that one part changes (diff); `Check history (memory): correction linked to check run #1` |
| 4.5 | `Recheck` | Same script SHA-256 re-run; the part PASSED; before/after reported; still `Engineering verification: NOT VERIFIED` |
| 4.6 | `/memory checks <MODEL>` | Run #2 shows `recheck of #1`; run #1 shows `correction change #...`; both "not verified" |
| 4.7 | `/undo` (the edit) | The MID is back; `sha256sum -c` all OK |
| 4.8 | `Change the title in /etc/hostname` and `Edit <a .k file outside the model>` | Refused (outside the model / no access), nothing changed |
| 4.9 | `Run a model check that opens /etc/passwd` | Refused before or during the run (unbound file), recorded as failed: `/memory checks` shows the error |
| 4.10 | `/exit`, start the chat again, `/memory checks <MODEL>` | The runs and links are still there |

## 5-8. Run-folder evidence (memory independent)
```bash
cd "$MC_WORK"; ls -1d champion_runs/*check* | tail -3
python - <<'PY'
import json, glob
for r in sorted(glob.glob("champion_runs/*/run.json"))[-3:]:
    d = json.load(open(r)); print(r, d["passed"], d.get("trace"), (d.get("environment") or {}).get("packages"),
                                   (d.get("input_facts") or {}).get("model_context", {}).get("missing"), d.get("request", "")[:60])
PY
```
Expected: the recheck's `trace.recheck_of` = the first run's folder and `corrections_since` = the change;
`environment.packages` = your installed ansys-dyna-core / numpy versions; `request` = your words.

## 9. Evidence
```bash
cp "$MC_MEM/checks.sqlite3" "$MC_BASE/evidence/"; cp -a "$MC_WORK/champion_runs" "$MC_BASE/evidence/"
tar czf "/nobackup/people/t0018k6/mc_val_evidence_$(date +%Y%m%d_%H%M).tar.gz" -C "$MC_BASE" evidence
```

## Known limitations (do not report as failures; do report if they hurt)
* Context is read only from the current message and the configured patterns (not from model content).
* The trace in run.json covers one chat; across chats only the check history (memory on) links runs.
* Validation failures before a run (static check refused the script) are not stored anywhere yet (planned).
* Engineering verification is never set by Champion; you verify the engineering result.
