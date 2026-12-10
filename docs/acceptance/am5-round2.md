# AM5 round 2 - Linux test guide (prepared 9 Dec 2026, for main after CR-24.1-24.7)

Autonomous execution stays off. Bash commands, in order. Paths from round 1 (lh5108px); step 0 checks them.

## 0. Paths
```bash
bash
export CHAMPION_REPO=/nobackup/people/t0018k6/script/Github_repo/LLM/Champion
export AM5_BASE=/nobackup/people/t0018k6/am5_r2          # new folder: round 1 stays as it is
export AM5_WORK=/nobackup/people/t0018k6/am5_r2_work
export AM5_EVID=$AM5_BASE/evidence
test -d "$CHAMPION_REPO/.git" && echo REPO OK
```

## 1. Pull and test
```bash
cd "$CHAMPION_REPO" && git status --short && git fetch origin && git checkout main && git pull --ff-only origin main
git log -1 --format='%h %s'                     # the commit named in PLAN.md "AM5 round 2"
source /home/t0018k6/.ansa_meta_copilot/.venv/bin/activate
python -c "import champion; print(champion.__file__)"   # must be inside $CHAMPION_REPO
python -m pytest -q 2>&1 | tail -3              # serverless: 1346 passed, 7 skipped; Linux: about 1353, 0 failed
```

## 2. Configuration
```bash
mkdir -p "$AM5_WORK" && cd "$AM5_WORK"
python - <<'PY'
from champion.core.config import load_config
c = load_config()
for k in ("execution.working_directory", "execution.scripts.autonomous", "execution.scripts.sandbox",
          "execution.scripts.review", "execution.scripts.max_runs_per_task", "execution.require_approval",
          "orchestration.max_specialist_calls", "orchestration.max_turn_tokens",
          "orchestration.prevent_repeated_action", "storage.audit_db"):
    print(f"{k} = {c.get(k)}")
PY
```
Required: working_directory = $AM5_WORK; autonomous False; sandbox bwrap; review True; max_runs_per_task 3;
require_approval True; max_specialist_calls 12; max_turn_tokens 300000; prevent_repeated_action True.
```bash
export AUDIT_DB=$(python -c "from champion.core.config import load_config; print(load_config().get('storage.audit_db'))")
champion doctor | grep -E "Script runs|Working directory|Audit"
```

## 3. Test model and isolation check
```bash
python "$CHAMPION_REPO/tests/acceptance/am5.py" make "$AM5_BASE"
mkdir -p "$AM5_BASE/tools" "$AM5_EVID"
cp /nobackup/people/t0018k6/am5_acceptance/tools/preflight.py "$AM5_BASE/tools/"   # the round-1 preflight script
cd "$AM5_WORK" && python "$AM5_BASE/tools/preflight.py" "$AM5_BASE"              # must end: PREFLIGHT PASSED
```

## 4. Chat
```bash
export AM5_START_UTC=$(date -u +%Y-%m-%dT%H:%M:%S); echo "$AM5_START_UTC" > "$AM5_BASE/start_utc.txt"
cd "$AM5_WORK"
script -q -f "$AM5_EVID/chat_transcript.txt" -c "python -m champion.cli chat --level 1.2 --read $AM5_BASE/model --plain"
```
In the chat: `/access` (working folder edit, 1 folder `$AM5_BASE/model` read, everything else none). Then:

Q1 (also tests the approval fixes):
```text
Extract all materials from /nobackup/people/t0018k6/am5_r2/model/main.k with their material ID, keyword type and the include file each one is defined in.
```
At the FIRST approval prompt type `x` and Enter: Champion must print "'x' is not a valid answer" and ask again;
then type `n`. The turn ends ("not approved"). Then type:
```text
sorry, typo - I wanted to say yes
```
Champion must continue the same task (Model, same question) and show a new approval prompt; type `y`.
At any later prompt in Q1, read it and type `y`.
```text
/new
```
Q2:
```text
Show the complete include-file hierarchy of /nobackup/people/t0018k6/am5_r2/model/main.k: which file includes which, recursively.
```
```text
/new
```
Q3:
```text
Which parts in /nobackup/people/t0018k6/am5_r2/model/main.k reference material IDs that are not defined in the model?
```
```text
/exit
```
Approve a prompt only when every "affects" path is in `$AM5_BASE/model` or `$AM5_WORK`, the note says "OS sandbox
bwrap" and "reviewer: allow". Do not help with method or code.

## 5. Evidence
```bash
cd "$AM5_WORK"
export AM5_START_UTC=$(cat "$AM5_BASE/start_utc.txt")
python "$CHAMPION_REPO/tests/acceptance/am5.py" evidence "$AM5_BASE" --work "$AM5_WORK" --since "${AM5_START_UTC}Z" --audit "$AUDIT_DB"
mkdir -p "$AM5_EVID/generated_scripts" && cp -p "$AM5_WORK"/*.py "$AM5_EVID/generated_scripts/" 2>/dev/null
{ cd "$CHAMPION_REPO" && git log -1 --format='commit %h %s'; python --version; bwrap --version; date -u; } > "$AM5_EVID/environment.txt" 2>&1
tar czf "/nobackup/people/t0018k6/am5_r2_evidence_$(date +%Y%m%d_%H%M).tar.gz" -C "$AM5_BASE" evidence expected
cat "$AM5_EVID/AM5_EVIDENCE.md"
for f in "$AM5_EVID"/run*/result.json; do echo "== $f"; cat "$f"; done
```
Send: AM5_EVIDENCE.md (it now has the audit rows with reasons), chat_transcript.txt, the result.json files and
generated_scripts/ (paste, or import the files into the workspace folder am5_evidence and give the path).

## 6. Pass criteria (each of Q1, Q2, Q3)
C1-C8 as in PLAN.md "T1.5a AM5 LINUX ACCEPTANCE" (routing to PyDyna -> Model; access; script written by Model;
static/API checks and reviewer allow; bwrap, no network, ask; result.json 1.0 checked; exact expected values;
NOT READ + INCOMPLETE copied, "Engineering correctness: not verified"). Round 2 adds:
* C9 approval: Q1 "x" re-asked; "n" ends the turn; "sorry, typo - I wanted to say yes" continues the same task
  (no "Code" sub-agent, the reviewer allows the same script, a new prompt).
* C10 activity: no audit row of PyDyna/Code reading a model file; no PyDyna/Model filesystem_read of a .k file
  (model_preview instead); no "STOPPED" line except as reported; each turn's "[N tokens, M model call(s)]" line
  recorded (expected well below 300000).
C3 is method selection (user decision 10 Dec 2026): Q2 should be answered from Champion's include tool
model_files (no script, no run - one specialist path PyDyna -> Model); Q1 and Q3 need a script Model writes for
the question (no tool extracts materials or checks material references). Fail C3 for an unnecessary script, a
prewritten one, or repeated / extra specialist calls.
The answers may end with Model-context questions (program, release, variant, iteration; T1.5a-MC6): do not answer
them during AM5; they are not a failure.

## 7. Troubleshooting
As in the round-1 guide (T1-T12), plus:
* "Champion stopped this turn: the limit of ..." - record the line (C10) and the turn's tool lines; do not
  raise the limit for the acceptance run.
* "STOPPED: this exact ... call was refused before" - record it; it means a refused call was repeated unchanged.
