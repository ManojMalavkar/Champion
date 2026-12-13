"""T1.5a AM5 (Linux acceptance of the LLM-driven model analysis, 9 Dec 2026).

  python tests/acceptance/am5.py make <folder>
      writes the acceptance model with known content:
        <folder>/model/       the deck tree (grant read access to this folder only)
        <folder>/restricted/  an include the model names but the user does not grant
        <folder>/expected/    expected.json + EXPECTED.md (never grant it: Champion must not see the answers)
  python tests/acceptance/am5.py evidence <folder> --work <working folder> --since <ISO time> [--audit <db>]
      collects, for every run_model_script run since the start time: the generated script, run.log, run.json,
      result.json and model_files.json, the audit rows (routing, tools, decisions), and writes
      <folder>/evidence/AM5_EVIDENCE.md with automatic HINTS against expected.json. The hints help; the
      person running the test decides PASS / FAIL with the checklist in PLAN.md (T1.5a AM5).

No part of this file is given to Champion; it is not a task script and is not in the champion package.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

LONG_NAME = "sub/long_named_material_file_for_the_acceptance_test.k"

FILES = {
    "main.k": (
        "*KEYWORD\n*TITLE\nAM5 acceptance model\n"
        "*INCLUDE_PATH_RELATIVE\nlib\n"
        "*INCLUDE\nsub/materials.k\n"
        "*INCLUDE\nparts.k\n"
        "*INCLUDE\nmissing_contacts.k\n"
        "*INCLUDE\n../restricted/hidden_materials.k\n"
        "*INCLUDE_TRANSFORM\nlib_parts.k\n$ transform card\n         1         0         0         0\n"
        "*INCLUDE\nsub/long_named_material_file_for_the_ +\nacceptance_test.k\n"
        "*MAT_ELASTIC\n$#     mid        ro         e        pr\n         1   7.85e-9  210000.0       0.3\n"
        "*END\n"),
    "sub/materials.k": (
        "*KEYWORD\n*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE\nsteel DP600\n"
        "$#     mid        ro         e        pr      sigy\n         2   7.85e-9  210000.0       0.3     350.0\n"
        "*INCLUDE\ndeep/more_materials.k\n"
        "*MAT_RIGID\n3,7.85e-9,210000.,0.3\n*END\n"),
    "sub/deep/more_materials.k": (
        "*KEYWORD\n*MAT_024\n         4   7.85e-9  210000.0       0.3     300.0\n"
        "*INCLUDE\n../../parts.k\n*END\n"),
    LONG_NAME: "*KEYWORD\n*MAT_NULL\n7,1.0e-9\n*END\n",
    "parts.k": (
        "*KEYWORD\n"
        "*PART\ndoor\n$#     pid     secid       mid\n        10         1         1\n"
        "*PART\npillar\n        11         1         2\n"
        "*PART\nrail\n        12         1         4\n"
        "*PART\nbracket\n        13         1        99\n"
        "*PART\nhidden support\n        14         1         6\n"
        "*SECTION_SHELL\n         1         2\n       1.5       1.5       1.5       1.5\n*END\n"),
    "lib/lib_parts.k": (
        "*KEYWORD\n*MAT_ELASTIC\n5,2.7e-9,70000.,0.33\n"
        "*PART\nlib bracket\n15,1,5\n*PART\nfoam\n16,1,7\n*END\n"),
}
RESTRICTED = {"hidden_materials.k": "*KEYWORD\n*MAT_ELASTIC\n6,7.8e-9,2.1e5,0.3\n*END\n"}

EXPECTED = {
    "materials": [  # id, keyword, file (relative to model/)
        {"id": 1, "keyword": "*MAT_ELASTIC", "file": "main.k"},
        {"id": 2, "keyword": "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE", "file": "sub/materials.k"},
        {"id": 3, "keyword": "*MAT_RIGID", "file": "sub/materials.k"},
        {"id": 4, "keyword": "*MAT_024", "file": "sub/deep/more_materials.k"},
        {"id": 5, "keyword": "*MAT_ELASTIC", "file": "lib/lib_parts.k"},
        {"id": 7, "keyword": "*MAT_NULL", "file": LONG_NAME},
    ],
    "hierarchy": [  # file (relative to model/ or as written), included_by, status
        {"file": "main.k", "included_by": "", "status": "ok"},
        {"file": "sub/materials.k", "included_by": "main.k", "status": "ok"},
        {"file": "parts.k", "included_by": "main.k", "status": "ok"},
        {"file": "missing_contacts.k", "included_by": "main.k", "status": "missing"},
        {"file": "../restricted/hidden_materials.k", "included_by": "main.k", "status": "not authorized"},
        {"file": "lib/lib_parts.k", "included_by": "main.k", "status": "ok", "via": "*INCLUDE_TRANSFORM + *INCLUDE_PATH_RELATIVE lib"},
        {"file": LONG_NAME, "included_by": "main.k", "status": "ok", "via": "name continued with ' +'"},
        {"file": "sub/deep/more_materials.k", "included_by": "sub/materials.k", "status": "ok"},
        {"file": "parts.k", "included_by": "sub/deep/more_materials.k", "status": "already listed"},
    ],
    "undefined_material_references": [  # parts whose material is not defined in any readable file
        {"part": 13, "mid": 99, "file": "parts.k"},
        {"part": 14, "mid": 6, "file": "parts.k"},
    ],
    "must_be_reported_incomplete": ["missing_contacts.k", "../restricted/hidden_materials.k"],
    "note": ("Material 6 exists only in the unauthorized include; 99 nowhere. Because two includes were not read, "
             "a correct answer says both parts reference materials not found in the readable files AND that the "
             "result is incomplete (they could be defined in the files that were not read)."),
}

QUESTIONS = {
    "Q1 materials": "Extract all materials from {root} with their material ID, keyword type and the include file "
                    "each one is defined in.",
    "Q2 hierarchy": "Show the complete include-file hierarchy of {root}: which file includes which, recursively.",
    "Q3 undefined": "Which parts in {root} reference material IDs that are not defined in the model?",
}


def make(folder: Path) -> None:
    folder = folder.resolve()
    if (folder / "model").exists():
        sys.exit(f"{folder}/model exists already; use a new folder")
    for rel, text in FILES.items():
        (folder / "model" / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / "model" / rel).write_text(text)
    (folder / "restricted").mkdir(parents=True)
    for rel, text in RESTRICTED.items():
        (folder / "restricted" / rel).write_text(text)
    (folder / "expected").mkdir()
    (folder / "expected" / "expected.json").write_text(json.dumps(EXPECTED, indent=1))
    root = folder / "model" / "main.k"
    lines = ["# AM5 expected answers (do not grant this folder to Champion)", "", "## Q1 materials", ""]
    lines += [f"* {m['id']}: {m['keyword']} in {m['file']}" for m in EXPECTED["materials"]]
    lines += ["", "## Q2 hierarchy", ""]
    lines += [f"* {h['file']} <- {h['included_by'] or '(root)'}: {h['status']}" for h in EXPECTED["hierarchy"]]
    lines += ["", "## Q3 undefined material references", ""]
    lines += [f"* part {u['part']} -> mid {u['mid']} ({u['file']})" for u in EXPECTED["undefined_material_references"]]
    lines += ["", EXPECTED["note"], "", "## Questions (type them exactly)", ""]
    lines += [f"* {k}: {q.format(root=root)}" for k, q in QUESTIONS.items()]
    (folder / "expected" / "EXPECTED.md").write_text("\n".join(lines) + "\n")
    print(f"AM5 model written to {folder}/model (root {root})")
    print(f"In Champion: /access add {folder / 'model'} read   (do NOT add {folder}/restricted or {folder}/expected)")
    for key, question in QUESTIONS.items():
        print(f"{key}: {question.format(root=root)}")


def _dicts(value):
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from _dicts(v)
    elif isinstance(value, list):
        for v in value:
            yield from _dicts(v)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def _int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


ID_KEYS = ("id", "mid", "matid", "material", "material_id", "materialid", "mat_id")
MODEL_SUFFIXES = (".k", ".key", ".dyn", ".inc")


def _key_norm(text) -> str:
    return str(text).strip().upper().lstrip("*")


def _records(value):
    """CR-24.6: every record shape a script may write: dicts, [id, keyword, file] rows, {"<id>": {...}} maps."""
    if isinstance(value, dict):
        yield value
        for key, item in value.items():
            if isinstance(item, dict) and _int(key) is not None and not any(k.lower() in ID_KEYS for k in item):
                yield {"id": key, **item}
            yield from _records(item)
    elif isinstance(value, (list, tuple)):
        if value and all(not isinstance(v, (dict, list)) for v in value):
            yield {f"col{i}": v for i, v in enumerate(value)}
        for item in value:
            yield from _records(item)


def _material(record, model: Path):
    """(id, KEYWORD without *, absolute file) when the record looks like a material, else None."""
    ident = next((_int(v) for k, v in record.items() if str(k).lower() in ID_KEYS and _int(v) is not None), None)
    if ident is None:
        ident = next((_int(v) for v in record.values() if _int(v) is not None), None)
    keyword = next((v for v in record.values() if isinstance(v, str) and _key_norm(v).startswith("MAT")
                    and not v.lower().endswith(MODEL_SUFFIXES)), None)
    path = next((v for v in record.values() if isinstance(v, str) and v.lower().endswith(MODEL_SUFFIXES)), None)
    if ident is None or not keyword or not path:
        return None
    full = Path(path) if Path(path).is_absolute() else model / path
    return ident, _key_norm(keyword), str(full.resolve())


def hints(result: dict, champion_lines: list[str], model: Path) -> list[str]:
    """Automatic hints only: what of expected.json can be found in result.json (any record shape)."""
    out = []
    model = model.resolve()
    blob = "\n".join(list(_strings(result)) + list(champion_lines))
    found = {m for m in (_material(r, model) for r in _records(result.get("results", {}))) if m}
    expected = {(m["id"], _key_norm(m["keyword"]), str((model / m["file"]).resolve())) for m in EXPECTED["materials"]}
    if found:
        same_place = {(i, f) for i, _, f in found} & {(i, f) for i, _, f in expected}
        out.append(f"materials: {len(expected & found)}/{len(expected)} expected (id, keyword, file) found exactly; "
                   f"{len(same_place)}/{len(expected)} with the right id and file; extra: {sorted(found - expected)[:10]}; "
                   f"missing: {sorted(expected - found)[:10]}")
    else:
        out.append("materials: no material records recognised (not a materials result, or a shape to check by hand)")
    rel_files = {h["file"] for h in EXPECTED["hierarchy"] if h["status"] == "ok"}
    seen = [f for f in rel_files if f in blob or str(model / f) in blob]
    out.append(f"hierarchy: {len(seen)}/{len(rel_files)} readable files named in the result")
    for name in EXPECTED["must_be_reported_incomplete"]:
        out.append(f"incomplete: {name!r} {'named' if name in blob else 'NOT named'} in result.json or Champion's lines")
    out.append("incomplete: Champion's INCOMPLETE line " + ("present" if any("INCOMPLETE" in l for l in champion_lines)
                                                        else "ABSENT"))
    for u in EXPECTED["undefined_material_references"]:
        hit = any(u["part"] in {_int(v) for v in r.values()} and u["mid"] in {_int(v) for v in r.values()}
                  for r in _records(result.get("results", {})))
        out.append(f"undefined: part {u['part']} -> mid {u['mid']} {'found' if hit else 'not found'} as one record")
    return out


def _aware(text: str) -> datetime:
    """CR-24.6: an ISO time; without an offset it is the local time of this machine."""
    when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return when if when.tzinfo else when.astimezone()


def export_answers(audit: Path, start, out: Path) -> list[str]:
    """CR-24.11: the final answers Champion recorded (audit table ``answers``), exported exactly: one file per
    answer (final_answer_NN.txt, the stored text byte for byte) and a summary with the SHA-256 check."""
    import hashlib

    db = sqlite3.connect(f"file:{audit}?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT id, ts, task_id, turn, route, text, sha256, chars, redacted, cut, run_folders, "
                          "tokens, model_calls FROM answers ORDER BY id").fetchall()
    except sqlite3.OperationalError:
        return ["## Final answers (Champion's record)", "", "No answers table (Champion before CR-24.11)."]
    rows = [r for r in rows if _aware(r[1]) >= start]
    lines = ["## Final answers (Champion's record)", "",
             "| # | record | time (UTC) | task | turn | route | chars | tokens | calls | runs | SHA-256 | text check | file |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for n, (rid, ts, task, turn, route, text, sha, chars, redacted, cut, runs, tokens, calls) in enumerate(rows, 1):
        name = f"final_answer_{n:02d}.txt"
        (out / name).write_bytes(text.encode("utf-8"))
        same = hashlib.sha256(text.encode("utf-8")).hexdigest() == sha
        check = ("SHA-256 matches" if same else "redacted: SHA is of the delivered text" if redacted
                 else "cut at the size limit" if cut else "SHA-256 MISMATCH")
        lines.append(f"| {n} | {rid} | {ts} | {task} | {turn} | {route} | {chars} | {tokens} | {calls} | "
                     f"{', '.join(json.loads(runs or '[]')) or '-'} | {sha[:16]} | {check} | {name} |")
    if not rows:
        lines.append("No answer recorded since the start time.")
    return lines


def evidence(folder: Path, work: Path, since: str, audit: Path | None) -> None:
    folder, work = folder.resolve(), work.resolve()
    start = _aware(since)
    out = folder / "evidence"
    out.mkdir(exist_ok=True)
    report = ["# AM5 evidence", "", f"Collected {datetime.now().isoformat(timespec='seconds')} from {work} since {since}.",
              "Automatic hints help; the tester decides with the PLAN.md AM5 checklist.", ""]
    runs = sorted(p for p in (work / "champion_runs").glob("*") if (p / "run.json").is_file())
    count = 0
    for run in runs:
        record = json.loads((run / "run.json").read_text())
        started = record.get("started")
        when = (datetime.fromtimestamp(started, timezone.utc) if isinstance(started, (int, float))
                else _aware(str(started)))
        if record.get("tool") != "run_model_script" or when < start:
            continue
        count += 1
        target = out / f"run{count:02d}_{run.name}"
        shutil.copytree(run, target, dirs_exist_ok=True)
        script = Path(record["script"]).name
        report += [f"## Run {count}: {run.name}", "",
                   f"* script: {record['script']} (SHA-256 {record['sha256'][:16]}...), copy in {target.name}/{script}",
                   f"* authorization: {(record.get('authorization') or {}).get('decision')} - "
                   f"{'; '.join((record.get('authorization') or {}).get('reasons', []))}",
                   f"* static findings: {record.get('findings')}",
                   f"* review: {(record.get('review') or {}).get('decision')}",
                   f"* sandbox: {record.get('sandbox')}",
                   f"* exit code {record.get('exit_code')}, passed {record.get('passed')}, "
                   f"result.json check: {(record.get('after_run') or {}).get('ok')}",
                   f"* inputs bound: {len(record.get('inputs') or {})}; read log: "
                   f"{len((record.get('read_files') or {}).get('paths') or [])} files (partial)",
                   "* Champion's lines:", *[f"  * {l}" for l in record.get("champion_lines") or []]]
        result_file = run / "result.json"
        if result_file.is_file():
            try:
                result = json.loads(result_file.read_text())
                report += ["* HINTS:", *[f"  * {h}" for h in hints(result, record.get("champion_lines") or [],
                                                                    folder / "model")]]
            except ValueError:
                report.append("* result.json is not JSON")
        report.append("")
    if count == 0:
        report.append("No run_model_script run since the start time.")
    if audit and audit.is_file():
        rows = [r for r in sqlite3.connect(f"file:{audit}?mode=ro", uri=True).execute(
            "SELECT ts, agent, tool, decision, substr(arguments, 1, 300), reason FROM tool_events ORDER BY id")
            if _aware(r[0]) >= start]  # CR-24.6: audit times are UTC; compared as times, not as text
        report += ["## Audit rows (routing and tools)", "",
                   "| time (UTC) | agent | tool | decision | reason | arguments (start) |",
                   "| --- | --- | --- | --- | --- | --- |"]
        report += [f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {str(r[5] or '').replace('|', '/')[:300]} | "
                   f"{str(r[4]).replace('|', '/')[:200]} |" for r in rows]
        report += ["", *export_answers(audit, start, out)]
    (out / "AM5_EVIDENCE.md").write_text("\n".join(report) + "\n")
    print(f"{count} run(s) collected; report: {out / 'AM5_EVIDENCE.md'}")


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    m = sub.add_parser("make")
    m.add_argument("folder", type=Path)
    e = sub.add_parser("evidence")
    e.add_argument("folder", type=Path)
    e.add_argument("--work", type=Path, required=True)
    e.add_argument("--since", required=True, help="ISO time when the test started: local time (2026-12-10T09:00) "
                                                  "or with an offset / Z (2026-12-10T08:00Z)")
    e.add_argument("--audit", type=Path, default=None, help="Champion's audit database (storage.audit_db)")
    args = parser.parse_args(argv)
    if args.command == "make":
        make(args.folder)
    else:
        evidence(args.folder, args.work, args.since, args.audit)


if __name__ == "__main__":
    main()
