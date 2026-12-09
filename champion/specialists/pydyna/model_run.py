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
"""

from __future__ import annotations

import json
import math

from champion.execution.scripts import Finding, default_reviewer, host_python, make_script_tool
from champion.policy.scope import PolicyDenied
from champion.specialists.pydyna.model_files import DENIED, MISSING, NOT_FILE, OK, describe, model_tree

SCHEMA_VERSIONS = ("1.0",)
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
    tree = json.dumps({"root": readable[0].path, "files": [f.as_dict() for f in files]}, indent=1)
    return bound, {TREE_FILE: tree}, lines


def _finite(value) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_finite(v) for v in value.values())
    if isinstance(value, list):
        return all(_finite(v) for v in value)
    return True


def check_result(context, run, record):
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
    verification = data.get("verification") or {}
    if isinstance(verification, dict) and verification.get("engineering_verified") is True:
        problems.append("engineering_verified cannot be set by a script (only Champion's verification step can)")
    if problems:
        return False, ["result.json: INVALID - " + "; ".join(problems)]
    if data["status"] == "failed":
        return False, [f"result.json: the script reports status failed: {str(data.get('error', ''))[:300]}"]
    shown = json.dumps(data["results"], ensure_ascii=False)
    return True, ["result.json: valid (contract " + data["schema_version"] + "); results: "
                  + (shown[:6000] + (" ... (cut; all of it in result.json)" if len(shown) > 6000 else ""))]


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
                  "after_run": check_result})
