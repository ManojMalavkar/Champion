"""T1.5a-MC-W P1/P2 (F1, F9; user decisions 3-4, 26 Dec 2026): correction records and check-run links.

* ``check_runs(model)``: read-only list of the earlier check runs of a model - this session or another one (memory
  on), or the run folders of this working folder (memory off) - with the result.json path, its evidence status,
  whether the model changed since, the proposed corrections and the links. A later message ("apply the
  correction") finds the check this way instead of guessing (F1).
* ``source_check``: the check run a correction comes from is validated in trusted code: its result.json is the
  recorded one, it proposes exactly this change (file, old, new) and every model file still has the SHA-256 the
  check saw. A failing source refuses the edit before anything is asked; a missing source never bypasses the
  diff, the approval or the record (decision 3: recorded as "no source check").
* ``correction_record``: the structured record (correction id, source check, file, SHA-256 before / after,
  approval decision + time, change id) stored in run_links (decision 4).
* ``recheck_of`` on run_model_script: an explicit parent for a recheck when the history reports ambiguity.
"""

from __future__ import annotations

import contextvars
import dataclasses
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RECHECK_OF: contextvars.ContextVar = contextvars.ContextVar("champion_recheck_of", default=None)
RECHECK_WORDS = re.compile(r"\b(re-?check|re-?run|check\b.{0,60}\bagain|run\b.{0,60}\bagain)", re.I | re.S)
MAX_LISTED = 10


def sha256(path: str | os.PathLike) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def recheck_intent(context: Any) -> bool:
    from champion.specialists.pydyna.model_trace import context_words
    return bool(RECHECK_WORDS.search(context_words(context) or ""))


def runs_folder(context: Any) -> Path:
    name = context.config.get("execution.scripts.runs_folder") or "champion_runs"
    return Path(os.path.realpath(os.path.join(str(context.working_directory), name)))


def _load(folder: Path) -> tuple[dict | None, dict | None]:
    def read(name):
        try:
            return json.loads((folder / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return read("run.json"), read("result.json")


def _pairs(args: dict) -> list[tuple[str, str]]:
    """(old, new) of every change of a file_edit call."""
    pairs = []
    if isinstance(args.get("old_text"), str) and isinstance(args.get("new_text"), str):
        pairs.append((args["old_text"], args["new_text"]))
    for op in args.get("edits") or []:
        if not isinstance(op, dict):
            continue
        old = op.get("old_text") if op.get("old_text") is not None else op.get("expected_text")
        pairs.append((old if isinstance(old, str) else "", op.get("new_text") if isinstance(op.get("new_text"), str) else ""))
    return pairs


def _strip(text: str) -> str:
    return "\n".join(line.rstrip() for line in str(text).strip("\n").splitlines())


def model_changes(record: dict | None, cache: dict | None = None) -> list[str]:
    """Files of the model whose SHA-256 differs from the one the run saw ([] = unchanged); ['?'] = unknown."""
    files = (((record or {}).get("input_facts") or {}).get("model_identity") or {}).get("files") or []
    if not files:
        return ["?"]
    cache = {} if cache is None else cache
    changed = []
    for f in files:
        path = str(f.get("path"))
        if path not in cache:
            cache[path] = sha256(path)
        if cache[path] != f.get("sha256"):
            changed.append(Path(path).name)
    return changed


def source_check(folder: Path, row: dict | None, path: str, args: dict, label: str,
                 cache: dict | None = None) -> tuple[str | None, str | None]:
    """(check id of the matching proposal, problem). ``row``: the history row (memory on) or None."""
    record, result = _load(folder)
    if record is None or result is None:
        return None, f"{label}: its run folder {folder} has no readable run.json / result.json (evidence missing)"
    if row is not None and row.get("result_sha256") and sha256(folder / "result.json") != row["result_sha256"]:
        return None, f"{label}: its result.json changed since it was recorded; it is not used as evidence"
    changed = model_changes(record, cache)
    if changed:
        return None, (f"the model changed since {label} ({', '.join(changed[:5])}); its proposals may no longer "
                      "apply - recheck the model first")
    pairs = _pairs(args)
    real = os.path.realpath(path)
    matched = None
    for old, new in pairs or [("", "")]:
        found = None
        for c in ((result.get("results") or {}).get("checks") or []):
            for fix in (c.get("proposed_corrections") or []) if isinstance(c, dict) else []:
                if (isinstance(fix, dict) and os.path.realpath(str(fix.get("file"))) == real
                        and _strip(fix.get("old", "")) == _strip(old) and _strip(fix.get("new", "")) == _strip(new)):
                    found = str(c.get("id"))
        if found is None:
            return None, (f"{label} does not propose this change of {Path(real).name} (old / new must be exactly "
                          "one of its proposed_corrections); use check_runs to see them, or apply it without a "
                          "source check only when the user specified the change")
        matched = matched or found
    return matched, None


def resolve_source(context: Any, source_run: str) -> tuple[Path | None, dict | None, int | None, str | None]:
    """(run folder, history row, run id, problem) of ``source_run`` ("11", "#11" or a run folder path)."""
    text = str(source_run).strip().lstrip("#")
    memory = getattr(context, "memory", None)
    if text.isdigit():
        if memory is None or getattr(memory, "checks", None) is None:
            return None, None, None, "check run numbers need the check history (memory is off); give the run folder"
        row = memory._safe("check history", memory.checks.run, int(text))
        if row is None:
            return None, None, None, f"check run #{text} is not in your check history (check_runs lists them)"
        return Path(row["run_folder"]), row, int(text), None
    folder = Path(os.path.realpath(os.path.join(str(context.working_directory), os.path.expanduser(text))))
    if folder.name == "result.json":
        folder = folder.parent
    runs = runs_folder(context)
    if runs not in folder.parents:
        return None, None, None, f"{folder} is not a run folder of {runs}"
    row = None
    if memory is not None and getattr(memory, "checks", None) is not None:
        rows = [r for r in memory._safe("check history", memory.checks.runs, None, 200) or []
                if os.path.realpath(r["run_folder"]) == str(folder)]
        row = rows[0] if rows else None
    return folder, row, (row["id"] if row else None), None


def find_source(context: Any, root: str, path: str, args: dict) -> tuple[Path | None, dict | None, int | None, str | None]:
    """No source given: the newest earlier check of this model (this chat or the history) that proposes exactly
    this change and saw the current model - the same evidence an explicit source must give, never the path alone."""
    from champion.specialists.pydyna.model_trace import _trace

    candidates: list[tuple[Path, dict | None, int | None]] = []
    memory = getattr(context, "memory", None)
    if memory is not None and getattr(memory, "checks", None) is not None:
        for r in memory._safe("check history", memory.checks.runs, root, 20) or []:
            candidates.append((Path(r["run_folder"]), r, r["id"]))
    known = {str(c[0]) for c in candidates}
    for r in reversed(_trace(context)["runs"]):
        if r["root"] == root and r["run_folder"] not in known:
            candidates.append((Path(r["run_folder"]), None, None))
    cache: dict = {}
    for folder, row, rid in candidates:
        check, problem = source_check(folder, row, path, args, "the check", cache)
        if problem is None:
            return folder, row, rid, check
    return None, None, None, None


def correction_record(*, root: str, file: str, before: str, after: str, change: int | None, source_run: int | None,
                      source_folder: str, source_check_id: str | None, approval: dict, request: str) -> dict:
    ident = hashlib.sha256(f"{root}\n{file}\n{before}\n{after}\n{change}".encode()).hexdigest()[:12]
    return {"correction_id": f"corr-{ident}", "root": root, "file": file, "before_sha256": before,
            "after_sha256": after, "change_id": change, "source_run": source_run,
            "source_run_folder": source_folder, "source_check": source_check_id,
            "source": "check" if source_folder else "no source check", "approval": approval,
            "request": request[:1000], "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


class ApprovalWatch:
    """Records the user's answer to the model_edit approval (decision and time) without changing it."""

    def __init__(self, context: Any) -> None:
        self.context, self.answer = context, None
        self.inner = getattr(context, "approver", None)

    def __enter__(self):
        inner = self.inner
        if inner is None:
            return self

        def approver(request):
            answer = inner(request)
            if getattr(request, "tool", "") in ("file_edit", "model_edit"):
                self.answer = {"decision": "approved" if answer is True else "rejected",
                               "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            return answer
        self.context.approver = approver
        return self

    def __exit__(self, *exc):
        if self.inner is not None:
            self.context.approver = self.inner
        return False


def with_recheck_of(tool: Any) -> Any:
    """run_model_script with an optional ``recheck_of`` (a check run number) for the check history."""
    schema = json.loads(json.dumps(tool.params_json_schema))
    schema["properties"]["recheck_of"] = {
        "anyOf": [{"type": "integer"}, {"type": "null"}], "default": None,
        "description": "Only when the check history reported an ambiguous recheck and the user chose the earlier "
                       "run: its check run number (check_runs lists them)."}
    if "required" in schema:
        schema["required"] = [*schema["required"], "recheck_of"]
    inner = tool.on_invoke_tool

    async def on_invoke_tool(ctx, raw: str):
        try:
            args = json.loads(raw or "{}")
        except ValueError:
            return await inner(ctx, raw)
        value = args.pop("recheck_of", None) if isinstance(args, dict) else None
        token = RECHECK_OF.set(value if isinstance(value, int) else None)
        try:
            return await inner(ctx, json.dumps(args) if isinstance(args, dict) else raw)
        finally:
            RECHECK_OF.reset(token)

    return dataclasses.replace(tool, params_json_schema=schema, on_invoke_tool=on_invoke_tool)


def link_lines(context: Any, run_id: int) -> list[str]:
    memory = getattr(context, "memory", None)
    link = memory.last_link() if memory is not None else {}
    lines = []
    if link.get("parent"):
        lines.append(f"Check history (memory): run #{run_id} is a recheck of check run #{link['parent']} ({link['how']})")
    elif link.get("ambiguous"):
        lines.append("Check history (memory): recheck parent ambiguous - earlier runs "
                     + ", ".join(f"#{r}" for r in link["ambiguous"]) + " of this check; NOT linked. Ask the user "
                     "which run this rechecks, then run again with recheck_of")
    if link.get("refused"):
        lines.append(f"Check history (memory): {link['refused']}")
    return lines


def list_runs(context: Any, model: str) -> str:
    from champion.specialists.pydyna.guard import target
    from champion.specialists.pydyna.model_files import OK, model_tree

    root = str(target(context, model))
    tree = model_tree(context, root)  # access checked here (PolicyDenied -> BLOCKED)
    root = tree[0].path if tree else root
    memory = getattr(context, "memory", None)
    cache: dict = {}
    lines = []
    if memory is not None and getattr(memory, "checks", None) is not None:
        rows = memory._safe("check history", memory.checks.runs, root, MAX_LISTED) or []
        session = getattr(memory, "session_id", "")
        lines.append(f"Check history of {root}: {len(rows)} run(s), newest first (at most {MAX_LISTED}).")
        for r in rows:
            folder = Path(r["run_folder"])
            record, result = _load(folder)
            lines += _describe(f"#{r['id']} {r['recorded_at'][:19]} ({'this' if r['session_id'] == session else 'another'} session)",
                               folder, record, r, cache)
            proposals = sum(c["proposed_corrections"] for c in r["results"])
            lines.append(f"    checks: {r['checks']} ({r['failed']} failed); {proposals} proposed correction(s)")
            lines += _summaries(f"#{r['id']}", folder, result, r)
            for link in r.get("links") or []:
                from champion.memory.checks import _link_text
                lines.append("    " + _link_text(link))
    else:
        lines.append(f"Check history: memory is off; run folders of {runs_folder(context)} that checked {root}:")
        found = 0
        folders = sorted((p for p in runs_folder(context).iterdir() if p.is_dir()), reverse=True) \
            if runs_folder(context).is_dir() else []
        for folder in folders:
            record, result = _load(folder)
            identity = ((record or {}).get("input_facts") or {}).get("model_identity") or {}
            if identity.get("root") != root:
                continue
            found += 1
            lines += _describe(folder.name, folder, record, None, cache)
            checks = ((result or {}).get("results") or {}).get("checks") or []
            proposals = sum(len(c.get("proposed_corrections") or []) for c in checks if isinstance(c, dict))
            lines.append(f"    checks: {len(checks)}; {proposals} proposed correction(s)")
            lines += _summaries(folder.name, folder, result, None)
            if found >= MAX_LISTED:
                break
        if not found:
            lines.append("  none")
    lines.append("To apply one proposed correction: apply_check_correction(run, line) - Champion takes it from the "
                 "recorded evidence. check_result(run) shows all findings and corrections of a run.")
    return "\n".join(lines)


def _summaries(label: str, folder: Path, result: dict | None, row: dict | None) -> list[str]:
    """T1.5a-MC-W P6: the run's proposed corrections in short form (source run, file, line, entity, old ->
    proposed), only from evidence that is present and unchanged."""
    from champion.specialists.pydyna.check_apply import correction_summaries

    if result is None:
        return []
    if row is not None and row.get("result_sha256") and sha256(folder / "result.json") != row["result_sha256"]:
        return ["      (corrections not shown: result.json changed since it was recorded)"]
    return correction_summaries(label, result)


def _describe(head: str, folder: Path, record: dict | None, row: dict | None, cache: dict) -> list[str]:
    result = folder / "result.json"
    if not result.is_file():
        evidence = "MISSING"
    elif row is not None and row.get("result_sha256") and sha256(result) != row["result_sha256"]:
        evidence = "CHANGED since it was recorded"
    else:
        evidence = "present"
    changed = model_changes(record, cache) if record else ["?"]
    current = "unknown (no identity)" if changed == ["?"] else ("same" if not changed else
                                                                 "changed (" + ", ".join(changed[:5]) + ")")
    script = Path(str((record or {}).get("script") or (row or {}).get("script") or "?")).name
    return [f"  {head} {script}", f"    result: {result} (evidence {evidence}); current model: {current}"]


def make_check_runs_tool() -> Any:
    from agents import function_tool

    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.tools.guard import run_guarded

    if not has_rule("check_runs"):
        register(ToolRule("check_runs", "read", "List earlier check runs of a model (read only)"))

    async def check_runs(ctx, model: str) -> str:
        """List the earlier check runs of an LS-DYNA model (this session and earlier sessions): run number, script,
        result.json path and whether it is intact, whether the model changed since, proposed corrections, links
        (recheck of, corrections). Read only. Use it when the user refers to an earlier check ("the last check",
        "apply the proposed correction") instead of searching folders.

        Args:
            model: root deck path of the model.
        """
        return await run_guarded(ctx, "check_runs", {"model": model}, lambda: list_runs(ctx.context, model))

    check_runs.__annotations__["ctx"] = __import__("agents").RunContextWrapper
    return function_tool(check_runs)
