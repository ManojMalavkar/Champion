"""T1.5a-MC-W P6 (Delta 7 W2/W3, 29 Dec 2026): earlier check evidence as concise summaries, and corrections
applied from that evidence by trusted code.

Linux Delta 7: "Which earlier checks of <model> are there, and what did they propose?" and "Apply only the
correction proposed by check run #16 for PID 70000072 at line 896790 of <model>" both stopped at the 300000-token
limit: check_runs gave only counts, so the Model sub-agent read every result.json in 12000-character chunks, and
the coordinators rewrote the apply request ("the history is in the model file", "do NOT modify").

* ``correction_summaries``: each proposed correction of a check result as one line - source run, file, line,
  entity ID, old value and proposed value (the fields that differ), from the recorded result.json.
* ``check_result``: a run's checks (outcome, coverage, findings, corrections) as a compact table, paged; the
  Model sub-agent uses it instead of reading result.json files.
* ``apply_check_correction``: Champion itself takes ONE correction from a recorded check run and hands it to
  model_edit (the one model-editing path: validation, diff, approval, change list, audit, /undo, correction
  record). Before anything is asked it verifies the source run (in the history), the evidence hash (result.json
  SHA-256 as recorded), the model fingerprint (every file as the run saw it), the current file hash and the
  expected old value at that line. Missing, changed or ambiguous evidence: BLOCKED, nothing is asked or changed.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from champion.specialists.pydyna.check_links import _load, _strip, model_changes, resolve_source, runs_folder, sha256

TOOL = "apply_check_correction"
SUMMARY_PER_RUN = 5
PAGE = 50
VALUE_CHARS = 60


def _values(old: str, new: str) -> tuple[str, str]:
    """(old value, proposed value): the fields that differ, else the stripped texts (shortened)."""
    a, b = re.split(r"[\s,]+", _strip(old).strip()), re.split(r"[\s,]+", _strip(new).strip())
    if len(a) == len(b):
        diff = [(x, y) for x, y in zip(a, b) if x != y]
        if diff:
            return " ".join(x for x, _ in diff)[:VALUE_CHARS], " ".join(y for _, y in diff)[:VALUE_CHARS]
    return _strip(old).strip()[:VALUE_CHARS], _strip(new).strip()[:VALUE_CHARS]


def _entity_id(text: str) -> str:
    found = re.findall(r"\d+", str(text or ""))
    return found[0] if found else ""


def corrections(result: dict | None) -> list[dict]:
    """Every proposed correction of a result.json, with its check id, entity (from the finding at the same file
    and line) and old / proposed value."""
    out = []
    for check in ((result or {}).get("results") or {}).get("checks") or []:
        if not isinstance(check, dict):
            continue
        entities = {}
        for finding in check.get("findings") or []:
            if isinstance(finding, dict):
                entities.setdefault((os.path.realpath(str(finding.get("file"))), finding.get("line")),
                                    str(finding.get("entity") or ""))
        for fix in check.get("proposed_corrections") or []:
            if not isinstance(fix, dict):
                continue
            file = os.path.realpath(str(fix.get("file")))
            entity = entities.get((file, fix.get("line")), "")
            old, new = _values(str(fix.get("old", "")), str(fix.get("new", "")))
            out.append({"check": str(check.get("id")), "file": file, "line": fix.get("line"), "entity": entity,
                        "entity_id": _entity_id(entity), "old_value": old, "new_value": new,
                        "old": str(fix.get("old", "")), "new": str(fix.get("new", "")),
                        "reason": str(fix.get("reason") or "")})
    return out


def summary_line(label: str, c: dict) -> str:
    entity = f" {c['entity']}" if c["entity"] else ""
    return f"{label} {Path(c['file']).name}:{c['line']}{entity}: {c['old_value']} -> {c['new_value']} (proposed)"


def correction_summaries(label: str, result: dict | None, limit: int = SUMMARY_PER_RUN) -> list[str]:
    found = corrections(result)
    lines = [summary_line(f"      {label}", c) for c in found[:limit]]
    if len(found) > limit:
        lines.append(f"      ... {len(found) - limit} more (check_result shows them all)")
    return lines


def evidence(context: Any, run: str) -> tuple[Path | None, dict | None, dict | None, int | None, str | None]:
    """(run folder, run.json, result.json, run id, problem). The result.json must be the recorded one."""
    folder, row, run_id, problem = resolve_source(context, str(run))
    if problem:
        return None, None, None, None, problem
    label = f"check run #{run_id}" if run_id else f"check run {folder}"
    record, result = _load(folder)
    if record is None or result is None:
        return None, None, None, run_id, f"{label}: its evidence is missing ({folder} has no readable run.json / result.json)"
    if row is None or not row.get("result_sha256"):
        return None, None, None, run_id, (f"{label}: no recorded SHA-256 of its result.json (it is not in the check "
                                          "history); its evidence cannot be verified")
    if sha256(folder / "result.json") != row["result_sha256"]:
        return None, None, None, run_id, f"{label}: its result.json changed since it was recorded; it is not used as evidence"
    identity = (record.get("input_facts") or {}).get("model_identity") or {}
    if row.get("fingerprint") and identity.get("fingerprint") != row["fingerprint"]:
        return None, None, None, run_id, f"{label}: its run.json model fingerprint differs from the recorded one"
    return folder, record, result, run_id, None


def check_result(context: Any, run: str, offset: int = 0) -> str:
    folder, record, result, run_id, problem = evidence(context, run)
    if problem:
        return f"BLOCKED: {problem}"
    label = f"#{run_id}" if run_id else folder.name
    lines = [f"Check run {label}: {Path(str(record.get('script') or '?')).name}; result {folder / 'result.json'} "
             "(evidence verified: SHA-256 as recorded)"]
    for check in ((result.get("results") or {}).get("checks") or []):
        if not isinstance(check, dict):
            continue
        findings = [f for f in check.get("findings") or [] if isinstance(f, dict)]
        coverage = check.get("coverage") or {}
        lines.append(f"- {check.get('id')} [{str(check.get('outcome')).upper()}] {len(findings)} finding(s); coverage: "
                     f"examined {coverage.get('examined', '?')} of {coverage.get('applicable', '?')} "
                     f"{coverage.get('entity', '')}".rstrip())
        for f in findings[offset:offset + PAGE]:
            lines.append(f"    finding {Path(str(f.get('file'))).name}:{f.get('line')} {f.get('entity', '')}: "
                         f"{str(f.get('observed', ''))[:120]}")
        if len(findings) > offset + PAGE:
            lines.append(f"    ... {len(findings) - offset - PAGE} more findings (check_result with offset "
                         f"{offset + PAGE})")
    fixes = corrections(result)
    lines.append(f"Proposed corrections: {len(fixes)} (not applied)")
    lines += [summary_line("   ", c) for c in fixes[offset:offset + PAGE]]
    if len(fixes) > offset + PAGE:
        lines.append(f"    ... {len(fixes) - offset - PAGE} more (check_result with offset {offset + PAGE})")
    lines.append("To apply one: apply_check_correction(run, line) - Champion takes it from this evidence.")
    return "\n".join(lines)


def _read_lines(path: str, start: int, count: int) -> list[str] | None:
    got = []
    try:
        with open(path, "rb") as handle:
            for number, raw in enumerate(handle, 1):
                if number >= start:
                    got.append(raw.decode("utf-8", errors="surrogateescape").rstrip("\r\n"))
                    if len(got) == count:
                        break
    except OSError:
        return None
    return got if len(got) == count else None


_TOKEN = re.compile(r"[^\s,]+")


def field_edit(actual: str, old: str, new: str) -> tuple[str | None, str]:
    """P6.1: the current line with ONLY the proposed values changed - every other byte kept (spacing, tabs,
    trailing blanks; the line ending is kept by file_edit). (new line, description) or (None, why not).

    The values are the tokens (runs of characters that are neither blank nor comma) where the recorded old and
    new lines differ. A value of the same width is replaced in place (e.g. columns 21-30 of a fixed-width
    *PART card); a shorter or longer one keeps the field's right edge (or, failing that, its left edge) and
    takes / gives back blanks next to it; in comma-separated lines the value sits between its commas. The result
    must be exactly the recorded new line (trailing blanks aside); otherwise nothing is applied (fail closed)."""
    if "\n" in _strip(old) or "\n" in _strip(new):
        return None, "the correction spans several lines; Champion applies only field values of one line"
    if actual.rstrip() != _strip(old):
        return None, "the line is not the recorded old text"
    have = [(m.start(), m.end(), m.group()) for m in _TOKEN.finditer(actual)]
    want = [m.group() for m in _TOKEN.finditer(_strip(new))]
    if len(have) != len(want):
        return None, "the correction is not a change of field values of the line (fields added or removed)"
    diffs = [(s, e, v) for (s, e, o), v in zip(have, want) if o != v]
    if not diffs:
        return None, "the correction changes no value"
    for align in ("right", "left"):
        line, ok = actual, True
        for s, e, v in reversed(diffs):  # right to left: earlier positions stay valid
            if "," in actual or len(v) == e - s:
                line = line[:s] + v + line[e:]
            elif align == "right":  # the value keeps the field's right edge
                a = e - len(v)
                if a >= s:
                    line = line[:s] + " " * (a - s) + v + line[e:]
                elif a >= 0 and not line[a:s].strip(" "):
                    line = line[:a] + v + line[e:]
                else:
                    ok = False
                    break
            else:  # the value keeps the field's left edge
                b = s + len(v)
                if b <= e:
                    line = line[:s] + v + " " * (e - b) + line[e:]
                elif not line[e:b].strip(" "):
                    line = line[:s] + v + line[b:]
                else:
                    ok = False
                    break
        if ok and _strip(line) == _strip(new):
            cols = ", ".join(f"columns {s + 1}-{e}" for s, e, _ in diffs)
            return line, f"field-level edit: only {cols} of the line change; every other byte is kept"
    return None, ("the recorded new line differs from the current line in more than its field values (layout); "
                  "Champion applies only value changes")


def select(context: Any, run: str, line: int | None, entity: str | None, model: str | None):
    """(args for model_edit, the chosen correction, run id, root, problem) - every check before anything is asked."""
    folder, record, result, run_id, problem = evidence(context, run)
    if problem:
        return None, None, run_id, None, problem
    label = f"check run #{run_id}" if run_id else f"check run {folder}"
    identity = (record.get("input_facts") or {}).get("model_identity") or {}
    root = str(identity.get("root") or "")
    if not root or not identity.get("files"):
        return None, None, run_id, None, f"{label}: no model identity recorded; its evidence cannot be verified"
    if model:
        named = os.path.realpath(os.path.join(str(context.working_directory), os.path.expanduser(model)))
        if named != os.path.realpath(root):
            return None, None, run_id, root, f"{label} checked {root}, not {named}"
    changed = model_changes(record)
    if changed:
        return None, None, run_id, root, (f"the model changed since {label} ({', '.join(changed[:5])}); its "
                                          "proposals may no longer apply - recheck the model first")
    found = corrections(result)
    pick = [c for c in found if (line is None or c["line"] == line)
            and (not entity or entity == c["entity_id"] or re.search(rf"\b{re.escape(str(entity))}\b", c["entity"]))]
    if len(pick) != 1:
        what = (f"{len(pick)} of its {len(found)} proposed corrections match" if found else "it proposes no correction")
        more = "\n".join(summary_line("  ", c) for c in pick[:5])
        return None, None, run_id, root, (f"{label}: {what}; Champion applies exactly one correction per request - "
                                          "name its line (and entity)" + (f"\n{more}" if more else ""))
    c = pick[0]
    files = {os.path.realpath(str(f.get("path"))): f.get("sha256") for f in identity.get("files") or []}
    if c["file"] not in files:
        return None, None, run_id, root, f"{label}: {c['file']} is not a file of the model the run checked"
    current = sha256(c["file"])
    if current is None or current != files[c["file"]]:
        return None, None, run_id, root, f"{Path(c['file']).name}: its current SHA-256 is not the one {label} saw"
    old_lines = _strip(c["old"]).split("\n")
    if not isinstance(c["line"], int) or c["line"] < 1:
        return None, None, run_id, root, f"{label}: the correction has no line number"
    actual = _read_lines(c["file"], c["line"], len(old_lines))
    if actual is None or _strip("\n".join(actual)) != _strip(c["old"]):
        return None, None, run_id, root, (f"{Path(c['file']).name} line {c['line']} is not the old value {label} "
                                          "recorded; nothing is applied")
    new_line, how = field_edit(actual[0], c["old"], c["new"]) if len(actual) == 1 else (None, "several lines")
    if new_line is None:  # P6.1: fail closed - never rewrite the line from the recorded (trimmed) text
        return None, None, run_id, root, f"{Path(c['file']).name} line {c['line']}: {how}; nothing is applied"
    c = dict(c, edit=how)
    args = {"path": c["file"], "expected_sha256": current, "source_run": str(run_id) if run_id else str(folder),
            "edits": [{"operation": "replace_lines", "start_line": c["line"], "end_line": c["line"],
                       "expected_text": actual[0], "new_text": new_line}]}
    return args, c, run_id, root, None


def _deny(context: Any, arguments: dict, reason: str) -> str:
    audit = getattr(context, "audit", None)
    if audit is not None:
        audit.record(tool=TOOL, arguments=arguments, access_level=context.level.name, decision="deny",
                     reason=f"{TOOL}: {reason}", agent="Model")
    return f"BLOCKED: {reason}. Nothing was changed."


def make_tools(model_edit: Any) -> tuple[Any, Any]:
    """(check_result, apply_check_correction). The second only calls ``model_edit``'s own invoke."""
    from agents import RunContextWrapper, function_tool

    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.tools.guard import run_guarded

    if not has_rule("check_result"):
        register(ToolRule("check_result", "read", "Show a recorded check run's checks and corrections (read only)"))
    if not has_rule(TOOL):
        register(ToolRule(TOOL, "write", "Apply one correction of a recorded check run via model_edit (asks)"))

    async def check_result_tool(ctx: RunContextWrapper, run: str, offset: int = 0) -> str:
        """Show an earlier check run's checks in short form: outcome, coverage, findings (file:line entity
        observed) and proposed corrections (file:line entity: old -> proposed), 50 per page. Read only. Use it
        instead of reading result.json files.

        Args:
            run: the check run number ("16", from check_runs or the run's result) or its run folder.
            offset: first finding / correction to show (paging).
        """
        return await run_guarded(ctx, "check_result", {"run": run, "offset": offset},
                                 lambda: check_result(ctx.context, run, max(0, int(offset or 0))))

    check_result_tool.__name__ = "check_result"
    check_result_tool.__annotations__["ctx"] = RunContextWrapper

    async def apply_tool(ctx: RunContextWrapper, run: str, line: int | None = None, entity: str | None = None,
                         model: str | None = None) -> str:
        """Apply ONE proposed correction of an earlier check run to the user's model. Champion takes the
        correction from the run's recorded evidence (never type old / new text yourself), verifies the run, its
        result.json hash, the model fingerprint, the file hash and the old value, then model_edit shows the diff
        and asks the user. Use it whenever the user asks to apply a correction from a check run.

        Args:
            run: the check run number ("16") or its run folder.
            line: the line of the correction (needed when the run proposes several).
            entity: the entity ID (e.g. the PID) when the user names it.
            model: the root deck the user named, if any.
        """
        context = ctx.context
        arguments = {"run": run, "line": line, "entity": entity, "model": model}
        args, chosen, run_id, root, problem = select(context, str(run), line, entity, model)
        if problem:
            return _deny(context, arguments, problem)
        recent = getattr(context, "recent_model_files", None)
        added = recent is not None and root not in recent
        if added:  # the user named this run; its recorded root is the model (for this call only)
            recent.append(root)
        try:
            result = str(await model_edit.on_invoke_tool(ctx, json.dumps(args)))
        finally:
            if added and root in recent:
                recent.remove(root)
        label = f"check run #{run_id}" if run_id else "the check run"
        head = (f"Correction from {label} (Champion took it from the recorded evidence: result.json SHA-256 as "
                f"recorded, model unchanged since the run, line checked): {summary_line('', chosen).strip()}"
                f"\n{chosen.get('edit', '')}")
        return f"{head}\n{result}"

    apply_tool.__name__ = TOOL
    apply_tool.__annotations__["ctx"] = RunContextWrapper
    return function_tool(check_result_tool, name_override="check_result"), function_tool(apply_tool, name_override=TOOL)
