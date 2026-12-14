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
import os
from pathlib import Path

from champion.engineering.context import ASK_KEYS, describe_context, infer_context  # D-MC6
from champion.memory.storage import cut, redact
from champion.specialists.pydyna.library import TRACKED_PACKAGES
from champion.specialists.pydyna.model_trace import context_words, engineering_request, note_run
from champion.execution.scripts import Finding, default_reviewer, host_python, make_script_tool
from champion.policy.scope import PolicyDenied
from champion.specialists.pydyna.model_files import (DENIED, MISSING, NOT_FILE, OK, REPEATED, describe,
                                                     describe_identity, model_identity, model_tree)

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
    from champion.specialists.pydyna.model_files import unread_notices
    lines += unread_notices(files)
    try:  # MC3: never blocks the check (D-MC8)
        identity = model_identity(files, timeout_seconds=float(context.config.get("files.model_timeout_seconds") or 600))
    except Exception as exc:  # noqa: BLE001
        identity = {"fingerprint": None, "complete": False, "root": readable[0].path, "files": [],
                    "incomplete": [f"identity not computed: {type(exc).__name__}: {str(exc)[:200]}"]}
    lines.append(describe_identity(identity))
    try:  # D-MC6: context only from the user's words and the configured path conventions; never blocks
        model_context = infer_context(readable[0].path, context_words(context),
                                      context.config.get("pydyna.model_context_patterns") or [])
    except Exception as exc:  # noqa: BLE001
        model_context = {"values": {}, "sources": {}, "conflicts": {}, "missing": list(ASK_KEYS),
                         "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    lines += describe_context(model_context)
    from champion.core.requests import remember_result_notices
    remember_result_notices(context, str(readable[0].path), [*lines, "Engineering correctness: not verified"])
    # CR-24.12 (AM5 round 3: a repeated include, status "already listed", was reported as not read): the manifest
    # says which files the run reads, which entries repeat a file already listed (read once), which are not read.
    tree = json.dumps({"root": readable[0].path, "files": [f.as_dict() for f in files],
                       "read": [f.path for f in readable],
                       "repeated": [f.path for f in files if f.status == REPEATED],
                       "not_read": [{"file": f.name, "status": f.status} for f in problems],
                       "identity": {k: identity[k] for k in ("fingerprint", "complete", "incomplete")}}, indent=1)
    return (bound, {TREE_FILE: tree, HELPER_FILE: helper_source()}, lines,
            {"model_identity": identity, "model_context": model_context})


HELPER_FILE = "champion_keywords.py"  # CR-24.12: optional keyword-text helper a script may import


def helper_source() -> str:
    return (Path(__file__).parent / "keyword_text.py").read_text(encoding="utf-8")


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


MAX_SOURCE_RECORDS = 500  # CR-24.12: records with a source keyword card checked per run


def source_records(value, out: list) -> list:
    """Result records that claim a specific source keyword card: an object with a string "keyword", a string
    "file" and a whole-number "line" (the keyword line). Other results are not checked."""
    if len(out) >= MAX_SOURCE_RECORDS:
        return out
    if isinstance(value, dict):
        if (isinstance(value.get("keyword"), str) and isinstance(value.get("file"), str)
                and isinstance(value.get("line"), int) and not isinstance(value.get("line"), bool)):
            out.append(value)
        for item in value.values():
            source_records(item, out)
    elif isinstance(value, list):
        for item in value:
            source_records(item, out)
    return out


def _bound_paths(record) -> set[str]:
    return {os.path.realpath(str(item.get("path"))) for item in (record.get("inputs") or {}).values()
            if isinstance(item, dict) and item.get("path")}


def source_problems(results, record) -> tuple[list[str], int]:
    """CR-24.12 (AM5 round 3, C7: *MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE reported without _TITLE): a record that
    names a keyword at file:line must name the keyword exactly as written on that line of a bound model file.
    Champion reads only bound (authorized) files, only up to the named lines. Returns (problems, records checked)."""
    records = source_records(results, [])
    bound = _bound_paths(record)
    wanted: dict[str, dict[int, list[dict]]] = {}
    problems = []
    for rec in records:
        path = os.path.realpath(rec["file"])
        if path not in bound:
            problems.append(f"record keyword {rec['keyword']!r}: file {rec['file'][:160]!r} is not one of the model "
                            "files Champion bound to the run")
            continue
        wanted.setdefault(path, {}).setdefault(rec["line"], []).append(rec)
    for path, lines in wanted.items():
        last, found = max(lines), {}
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for number, raw in enumerate(handle, start=1):
                if number in lines:
                    found[number] = raw.rstrip("\r\n")
                if number >= last:
                    break
        for number, recs in lines.items():
            text = found.get(number)
            for rec in recs:
                given = rec["keyword"].strip().lstrip("*")
                if text is None or not text.startswith("*"):
                    problems.append(f"record keyword {rec['keyword']!r}: line {number} of {Path(path).name} is not a "
                                    "keyword line (\"line\" must be the line of the keyword)")
                    continue
                words = text[1:].split()
                written = words[0].split(",")[0] if words else ""
                if given.upper() != written.upper():
                    problems.append(f"record keyword {rec['keyword']!r} at {Path(path).name}:{number} differs from the "
                                    f"deck, which has *{written}; report keywords exactly as written (options such "
                                    "as _TITLE included; a base keyword may be given in another field)")
    return problems[:20], len(records)


def read_status_problems(results, record, run) -> list[str]:
    """CR-24.12 (AM5 round 3: parts.k, included twice, was listed as not read): a file that a result lists under
    "files_not_read" must not be a bound file the run read. A repeated include of a readable file was read."""
    listed = results.get("files_not_read") if isinstance(results, dict) else None
    if not isinstance(listed, list):
        return []
    bound = _bound_paths(record)
    try:
        read = {os.path.realpath(p) for p in json.loads((run / ".champion_reads.json").read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        read = set()
    # CR-24.13: Champion's own list of what was not read (run.json, written by Champion, not by the script)
    identity = (record.get("input_facts") or {}).get("model_identity") or {}
    unread = {str(e).rsplit(": ", 1)[0] for e in identity.get("incomplete") or ()}
    problems = []
    for item in listed:
        # CR-24.13 (AM5 round 4: entries named the file under "path" / "name"): file, path and name alike
        names = ([item[k] for k in ("file", "path", "name") if isinstance(item.get(k), str) and item[k].strip()]
                 if isinstance(item, dict) else [item] if isinstance(item, str) else [])
        if not names or any(n in unread for n in names):
            continue  # one of Champion's NOT READ entries (missing / not authorized / not a file)
        hit = next((b for n in names for b in [_bound_match(n, bound)] if b), None)
        if hit:
            how = "and the script read it (Champion's read log)" if hit in read else "to the run"
            problems.append(f"files_not_read lists {names[0][:160]!r}, but Champion bound it {how}; a repeated "
                            "include (status \"already listed\") is read once - take files_not_read from "
                            "model_files.json \"not_read\"")
    return problems[:10]


def _bound_match(name: str, bound: set[str]) -> str:
    """The bound file ``name`` denotes: an absolute path, or a relative one (without "..") that ends a bound path."""
    if os.path.isabs(name):
        real = os.path.realpath(name)
        return real if real in bound else ""
    rel = os.path.normpath(name)
    if rel.startswith("..") or rel in (".", ""):
        return ""
    return next((b for b in sorted(bound) if b.endswith(os.sep + rel)), "")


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
    from champion.core.requests import remember_result_notices
    # Only trusted status formatter output, never arbitrary strings from result.json.
    start = next((i for i, line in enumerate(lines) if line == "Check status (Champion):"), None)
    if start is not None:
        remember_result_notices(context, "latest-check-status", lines[start:])
    first = lines[0] if lines else ""
    schema = "valid" if ok or "reports status failed" in first else "missing" if "MISSING" in first else "invalid"
    from champion.specialists.pydyna.library import record_run  # T1.5a-F: the version and its execution record
    library = record_run(context, record, passed=ok, schema=schema)
    from champion.specialists.pydyna.test_models import trial_lines  # T1.5a-B: test / reference deck runs
    results = None
    if ok:
        try:
            results = json.loads((run / RESULT_FILE).read_text(encoding="utf-8")).get("results")
        except (OSError, ValueError):
            results = None
    library += trial_lines(context, record, results if isinstance(results, dict) else None)
    library += evidence_lines(context, record, library)  # T1.5a-G: every status line, NOT PERFORMED with a reason
    if start is not None and library:
        remember_result_notices(context, "latest-check-status", [*lines[start:], *library])
    return ok, [*lines, *library, *history_lines(context, run, record, schema)]


def evidence_lines(context, record, shown) -> list[str]:
    """T1.5a-G (AC7, AC8): the status lines that are not already shown - built from run.json and the library's
    records (trusted code), never from result.json or the model."""
    from champion.specialists.pydyna.library import LibraryError, library_for, script_id_of, verified

    entry = None
    library = library_for(context)
    if library is not None and record.get("sha256"):
        try:
            entry = library.load(script_id_of(str(record.get("script"))), str(record["sha256"]))
        except LibraryError:
            entry = None
    records = (entry or {}).get("records") or {}
    lines = []
    if not any(line.lstrip().startswith("Sandbox test:") for line in shown):
        tests = [r for r in records.get("test") or [] if r.get("outcome") == "passed"]
        lines.append(f"  Sandbox test: PASSED earlier on {tests[-1].get('deck')} ({tests[-1].get('at', '')[:10]}, "
                     "this exact version)" if tests else
                     "  Sandbox test: NOT PERFORMED (no trial run of this version on a Champion test deck)")
    if not any(line.lstrip().startswith("Reference values:") for line in shown):
        checks = [r for r in records.get("verification") or [] if verified(r)]
        lines.append(f"  Reference values: MATCHED earlier on {checks[-1]['evidence'].get('reference')} "
                     f"(method level; provenance {checks[-1]['evidence'].get('provenance')}; tolerance "
                     f"{checks[-1]['evidence'].get('tolerance')}) - not a verification of this model's results"
                     if checks else "  Reference values: NONE (no reference deck with known values for this method)")
    reads = record.get("read_files") or {}
    paths = reads.get("paths") or []
    lines.append(f"  File reads logged: {len(paths)} file(s) (partial: Python-level opens only; native code and "
                 "server reads are not seen)" if reads else "  File reads logged: NOT AVAILABLE (no read log)")
    if entry is None and not any("Script library:" in line for line in shown):
        lines.append("  Script acceptance: NOT ACCEPTED (not in the script library)")
    return lines


# Platform review: only what this implementation knows for certain; program / release / variant / load case
# are added when the context step (D-MC6) knows them, never guessed.
HISTORY_CONTEXT = {"solver": "LS-DYNA", "preprocessor": "PyDyna"}


PACKAGES = TRACKED_PACKAGES  # CR-MC8: the library's list (one list); the run interpreter's versions -> run.json


def record_failure(context, run, record):
    """CR-MC7 after_failure: a run that exited non-zero or hit the time limit is evidence too (result schema
    \"not_checked\", the error from Champion's run record and run.log). Memory off: nothing."""
    from champion.specialists.pydyna.library import record_run  # T1.5a-F: a failed run is a record too
    return [*record_run(context, record, passed=False, schema="not_checked"),
            *history_lines(context, run, record, "not_checked")]


def history_lines(context, run, record, schema) -> list[str]:
    try:  # traceability in the run folder itself, memory on or off (written into run.json after this hook)
        identity = (record.get("input_facts") or {}).get("model_identity") or {}
        record["request"] = cut(redact(engineering_request(context)), 4000)  # CR-24.2 task, not "yes"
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
                                  request_text=engineering_request(context))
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
    checked = 0
    if isinstance(data.get("results"), dict) and not problems:  # CR-24.12
        found, checked = source_problems(data["results"], record)
        problems += found + read_status_problems(data["results"], record, run)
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
                  *status_block(record, checks or []),
                  *([f"  Source check: {checked} record(s) with a keyword card match the deck lines exactly"]
                    if checked else [])]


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
