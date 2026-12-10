"""T1.5a-M0.3 (9 Dec 2026): run_model_script - a model-analysis script (plain Python or PyDyna) on an LS-DYNA
model, on the existing M3 run (make_script_tool; no other execution framework).

* The agent gives ``inputs: ["model=<root deck>"]``. Champion's code (model_files.model_tree) finds the include
  tree and checks the user's read access for every file; every readable file is bound to the run
  (CR-23.4, identity checked again just before the run) and the guard refuses reads of anything else (CR-23.9).
* Champion writes ``model_files.json`` into the run folder: the tree with a status per file (the script reads the
  files from it; ``status == "ok"`` files only).
* The script must write ``result.json`` (contract 1.0, below); Champion checks it after the run (CR-23.6 hook):
  missing or invalid -> Run FAILED.
* Champion adds its own lines from the tree - never from the script - naming every include file that is missing
  or not authorized, so an incomplete answer is never silent.
* Static check: the M3 Python rules, the literal-path check and, when the script imports ansys.dyna, the
  installed PyDyna API check. Reviewer and approval as for every M3 run (run policy CR-23.3; autonomy off).
* T1.5a-MC2 (9 Dec 2026): structured check results. ``results.checks`` (optional) is a list of checks, each
  {"id", "description", "source": user_request | checklist | exploratory, "reference" (optional, e.g. the
  checklist item), "outcome": passed | failed | not_applicable | not_verified, "findings": [{"file", "line",
  "entity", "observed"}], "interpretation" (the AI's reading, kept apart from the observed data),
  "proposed_corrections": [{"file", "line", "old", "new", "reason"}]}. Every file named must be one of the
  files Champion bound to the run (taken from Champion's run record, not from the run folder). A failed check
  needs at least one finding. Champion then adds its own status block: script execution, result schema,
  engineering verification (always NOT VERIFIED here: a script never verifies engineering correctness) and
  the check implementation (script and SHA-256).
"""

from __future__ import annotations

import json
import math

from champion.engineering.context import ASK_KEYS, describe_context, infer_context  # D-MC6
from champion.memory.storage import cut, redact
from champion.specialists.pydyna.model_trace import note_run
from champion.execution.scripts import Finding, default_reviewer, host_python, make_script_tool
from champion.policy.scope import PolicyDenied
from champion.specialists.pydyna.model_files import (DENIED, MISSING, NOT_FILE, OK, describe, describe_identity,
                                                     model_identity, model_tree)

SCHEMA_VERSIONS = ("1.0",)
OUTCOMES = ("passed", "failed", "not_applicable", "not_verified")
SOURCES = ("user_request", "checklist", "exploratory")
MAX_CHECKS, MAX_FINDINGS = 500, 10_000
RESULT_FILE, RESULT_LIMIT = "result.json", 5_000_000
TREE_FILE = "model_files.json"
MAX_MODEL_FILES = 2000


def _whole(text: str, limit: int = 600) -> str:
    """CR-24.6 (AM5 round 1: "... gives everything el"): the reason whole, or cut at a word with " ..." ."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def model_findings(text: str) -> list[Finding]:
    from champion.specialists.pydyna import api_check
    from champion.specialists.pydyna.tools import PYDYNA_IMPORT, installed_catalog

    if not PYDYNA_IMPORT.search(text):
        return []  # plain Python: the M3 rules apply
    result = api_check.check_source(installed_catalog(), text, "script")
    return [Finding("error" if issue["severity"] == api_check.ERROR else "warning", issue["line"],
                    f"check_pydyna_script {issue['code']}: {issue['message']}") for issue in result["issues"]]


def expand(context, inputs: dict):
    """Trusted: the model's files as bound inputs, model_files.json, and Champion's lines about them."""
    if set(inputs) != {"model"}:
        raise PolicyDenied("run_model_script takes one input, model=<root deck path> (Champion adds its include "
                           "files itself)")
    files = model_tree(context, inputs["model"])
    readable = [f for f in files if f.status == OK]
    if len(readable) > MAX_MODEL_FILES:
        raise PolicyDenied(f"the model has {len(readable)} files, more than {MAX_MODEL_FILES}")
    bound = {"model": readable[0].path}
    bound.update({f"file{i:04d}": f.path for i, f in enumerate(readable[1:], 1)})
    problems = [f for f in files if f.status in (MISSING, DENIED, NOT_FILE)]
    lines = [f"Model files (Champion's include check): {len(readable)} readable and bound to the run, "
             f"{len(problems)} not read"]
    for f in problems[:50]:
        lines.append(f"NOT READ [{f.status}]: {f.name} (from {f.included_by} line {f.line}, {f.keyword})"
                     f"{': ' + _whole(f.reason) if f.reason else ''}")
    if problems:
        lines.append("The results above do not include the content of these files: they are INCOMPLETE.")
    try:  # MC3: never blocks the check (D-MC8)
        identity = model_identity(files, timeout_seconds=float(context.config.get("files.model_timeout_seconds") or 600))
    except Exception as exc:  # noqa: BLE001
        identity = {"fingerprint": None, "complete": False, "root": readable[0].path, "files": [],
                    "incomplete": [f"identity not computed: {type(exc).__name__}: {str(exc)[:200]}"]}
    lines.append(describe_identity(identity))
    try:  # D-MC6: context only from the user's words and the configured path conventions; never blocks
        model_context = infer_context(readable[0].path, getattr(context, "user_request", "") or "",
                                      context.config.get("pydyna.model_context_patterns") or [])
    except Exception as exc:  # noqa: BLE001
        model_context = {"values": {}, "sources": {}, "conflicts": {}, "missing": list(ASK_KEYS),
                         "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    lines += describe_context(model_context)
    tree = json.dumps({"root": readable[0].path, "files": [f.as_dict() for f in files],
                       "identity": {k: identity[k] for k in ("fingerprint", "complete", "incomplete")}}, indent=1)
    return bound, {TREE_FILE: tree}, lines, {"model_identity": identity, "model_context": model_context}


def _finite(value) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_finite(v) for v in value.values())
    if isinstance(value, list):
        return all(_finite(v) for v in value)
    return True


def _text(value, *, empty: bool = False) -> bool:
    return isinstance(value, str) and (empty or bool(value.strip()))


def _line(value) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)


def check_problems(checks, model_paths: set[str]) -> list[str]:
    """Why ``results.checks`` breaks the MC2 rules (empty list = valid)."""
    if not isinstance(checks, list):
        return ["results.checks must be a list"]
    if len(checks) > MAX_CHECKS:
        return [f"results.checks has more than {MAX_CHECKS} checks"]
    problems, ids, findings_total = [], set(), 0

    def model_file(where: str, value) -> None:
        if not _text(value) or value not in model_paths:
            problems.append(f"{where}: file {str(value)[:120]!r} is not one of the model files Champion bound to the run")

    for n, check in enumerate(checks, 1):
        where = f"check {n}"
        if not isinstance(check, dict):
            problems.append(f"{where} must be an object")
            continue
        if not _text(check.get("id")):
            problems.append(f"{where}: id must be a non-empty string")
        elif check["id"] in ids:
            problems.append(f"{where}: id {check['id']!r} is used twice")
        else:
            ids.add(check["id"])
            where = f"check {check['id']!r}"
        if not _text(check.get("description")):
            problems.append(f"{where}: description must be a non-empty string")
        if check.get("source") not in SOURCES:
            problems.append(f"{where}: source must be one of {', '.join(SOURCES)}")
        if check.get("outcome") not in OUTCOMES:
            problems.append(f"{where}: outcome must be one of {', '.join(OUTCOMES)} (got {check.get('outcome')!r})")
        for key in ("reference", "interpretation"):
            if key in check and check[key] is not None and not _text(check[key], empty=True):
                problems.append(f"{where}: {key} must be a string")
        findings = check.get("findings", [])
        if not isinstance(findings, list):
            problems.append(f"{where}: findings must be a list")
            findings = []
        findings_total += len(findings)
        if check.get("outcome") == "failed" and not findings:
            problems.append(f"{where}: a failed check needs at least one finding (the evidence)")
        for i, finding in enumerate(findings[:MAX_FINDINGS], 1):
            if not isinstance(finding, dict):
                problems.append(f"{where} finding {i} must be an object")
                continue
            model_file(f"{where} finding {i}", finding.get("file"))
            if not _line(finding.get("line")):
                problems.append(f"{where} finding {i}: line must be a whole number of at least 0")
        corrections = check.get("proposed_corrections", [])
        if not isinstance(corrections, list):
            problems.append(f"{where}: proposed_corrections must be a list")
            corrections = []
        for i, fix in enumerate(corrections, 1):
            if not isinstance(fix, dict):
                problems.append(f"{where} correction {i} must be an object")
                continue
            model_file(f"{where} correction {i}", fix.get("file"))
            if not _line(fix.get("line")):
                problems.append(f"{where} correction {i}: line must be a whole number of at least 0")
            if not (_text(fix.get("old"), empty=True) and _text(fix.get("new"), empty=True)) or fix.get("old") == fix.get("new"):
                problems.append(f"{where} correction {i}: old and new must be strings and differ")
            if not _text(fix.get("reason")):
                problems.append(f"{where} correction {i}: reason must be a non-empty string")
    if findings_total > MAX_FINDINGS:
        problems.append(f"more than {MAX_FINDINGS} findings in total")
    return problems[:20]


def status_block(record, checks) -> list[str]:
    """Champion's own status lines (MC2): from the run record and the checked result, never from the script."""
    lines = ["Check status (Champion):",
             f"  Script execution: PASSED (exit code {record.get('exit_code')})",
             "  Result schema: VALID (result.json contract 1.0)",
             "  Engineering verification: NOT VERIFIED (a script run does not verify engineering correctness; "
             "only the user's verification or an approved reference can)",
             f"  Check implementation: {record.get('script')} (SHA-256 {str(record.get('sha256'))[:16]}...)"]
    if checks:
        counts = {o: sum(1 for c in checks if c["outcome"] == o) for o in OUTCOMES}
        lines.append(f"  Checks: {len(checks)} (" + ", ".join(f"{n} {o.replace('_', ' ')}" for o, n in counts.items())
                     + ")")
        for c in checks[:50]:
            fixes = len(c.get("proposed_corrections") or [])
            lines.append(f"  - {c['id']} [{c['outcome'].upper()}] {c['source']}"
                         f"{' ' + c['reference'] if c.get('reference') else ''}: {len(c.get('findings') or [])} "
                         f"finding(s){f', {fixes} proposed correction(s) (not applied)' if fixes else ''}")
    return lines


def check_result(context, run, record):
    """After-run hook: the contract check, then (only with memory on) the check-history row (MC6). The history
    never changes the outcome: a memory problem adds one line and goes to /memory; the run folder is the evidence."""
    ok, lines = contract_check(context, run, record)
    first = lines[0] if lines else ""
    schema = "valid" if ok or "reports status failed" in first else "missing" if "MISSING" in first else "invalid"
    return ok, [*lines, *history_lines(context, run, record, schema)]


# Platform review: only what this implementation knows for certain; program / release / variant / load case
# are added when the context step (D-MC6) knows them, never guessed.
HISTORY_CONTEXT = {"solver": "LS-DYNA", "preprocessor": "PyDyna"}


PACKAGES = ("ansys-dyna-core", "numpy")  # CR-MC8: versions kept in run.json "environment" (API evidence)


def record_failure(context, run, record):
    """CR-MC7 after_failure: a run that exited non-zero or hit the time limit is evidence too (result schema
    \"not_checked\", the error from Champion's run record and run.log). Memory off: nothing."""
    return history_lines(context, run, record, "not_checked")


def history_lines(context, run, record, schema) -> list[str]:
    try:  # traceability in the run folder itself, memory on or off (written into run.json after this hook)
        identity = (record.get("input_facts") or {}).get("model_identity") or {}
        record["request"] = cut(redact(getattr(context, "user_request", "") or ""), 4000)
        record["trace"] = note_run(context, identity.get("root") or "", record.get("script") or "", str(run))
    except Exception as exc:  # noqa: BLE001 - never fails the check
        record["trace"] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    memory = getattr(context, "memory", None)
    if memory is None or getattr(memory, "checks", None) is None:
        return []  # memory off: checking is the same, nothing is stored
    try:
        data = json.loads((run / RESULT_FILE).read_text(encoding="utf-8")) if schema == "valid" else None
        known = ((record.get("input_facts") or {}).get("model_context") or {}).get("values") or {}
        run_id = memory.check_run(record, data, schema, context={**known, **HISTORY_CONTEXT}, capability="model_check",
                                  implementation="pydyna.run_model_script",
                                  request_text=getattr(context, "user_request", "") or "")
    except Exception as exc:  # noqa: BLE001 - a history problem never fails the check
        memory.problem(f"check history: {type(exc).__name__}: {exc}")
        run_id = None
    if run_id is None:
        return ["Check history (memory): NOT recorded (/memory shows the problem); the evidence is in the run folder"]
    return [f"Check history (memory): run #{run_id} recorded (/memory checks)"]


def contract_check(context, run, record):
    """Contract 1.0 of result.json (untrusted until this passes)."""
    path = run / RESULT_FILE
    if not path.is_file() or path.is_symlink():
        return False, [f"result.json: MISSING - the script must write {RESULT_FILE} in its run folder (contract 1.0)"]
    if path.stat().st_size > RESULT_LIMIT:
        return False, [f"result.json: INVALID - larger than {RESULT_LIMIT} bytes"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_constant=lambda c: float("nan"))
    except (ValueError, UnicodeDecodeError) as exc:
        return False, [f"result.json: INVALID - not JSON ({str(exc)[:120]})"]
    problems = []
    if not isinstance(data, dict):
        return False, ["result.json: INVALID - the top level must be an object"]
    if data.get("schema_version") not in SCHEMA_VERSIONS:
        problems.append(f"schema_version must be one of {', '.join(SCHEMA_VERSIONS)} (got {data.get('schema_version')!r})")
    if data.get("status") not in ("success", "failed"):
        problems.append("status must be success or failed")
    for key, kind in (("inputs", dict), ("results", dict), ("method", str)):
        if not isinstance(data.get(key), kind) or (kind is str and not data.get(key).strip()):
            problems.append(f"{key} must be a{'n object' if kind is dict else ' non-empty string'}")
    if not _finite(data):
        problems.append("numbers must be finite (no NaN or Infinity)")
    checks = data["results"].get("checks") if isinstance(data.get("results"), dict) else None
    if checks is not None:  # MC2: model files from Champion's run record (the script can write the run folder)
        bound = {str(item.get("path")) for item in (record.get("inputs") or {}).values() if isinstance(item, dict)}
        problems += check_problems(checks, bound)
    verification = data.get("verification") or {}
    if isinstance(verification, dict) and verification.get("engineering_verified") is True:
        problems.append("engineering_verified cannot be set by a script (only Champion's verification step can)")
    if problems:
        return False, ["result.json: INVALID - " + "; ".join(problems),
                       f"Check status (Champion): script execution PASSED (exit code {record.get('exit_code')}); "
                       "result schema INVALID; engineering verification NOT VERIFIED"]
    if data["status"] == "failed":
        return False, [f"result.json: the script reports status failed: {str(data.get('error', ''))[:300]}"]
    shown = json.dumps(data["results"], ensure_ascii=False)
    return True, ["result.json: valid (contract " + data["schema_version"] + "); results: "
                  + (shown[:6000] + (" ... (cut; all of it in result.json)" if len(shown) > 6000 else "")),
                  *status_block(record, checks or [])]


run_model_script = make_script_tool(
    "run_model_script", lambda context: host_python(context, name="host Python (model analysis)"),
    "Run a saved model-analysis script (plain Python or PyDyna) on an LS-DYNA model. Give inputs "
    "[\"model=<root deck path>\"]; Champion finds the include files, checks the user's access for each, binds the "
    "readable ones, writes model_files.json (the tree with a status per file) into the run folder and lets the "
    "script read only those files. The script must write result.json (schema_version \"1.0\", status, inputs, "
    "method, results). Champion checks the script (Python rules, the installed PyDyna API when it imports it), a "
    "reviewer checks it against the user's request, and the run is approved as for every script run. The result "
    "has the output, the checked result.json and Champion's list of include files that were not read.",
    extra_checks=(model_findings,), note="model analysis; reads only the model files Champion bound",
    reviewer=default_reviewer, with_inputs=True,
    spec_options={"reads_only_inputs": True, "expand_inputs": expand, "max_inputs": MAX_MODEL_FILES + 1,
                  "after_run": check_result, "after_failure": record_failure,
                  "package_versions": PACKAGES})
