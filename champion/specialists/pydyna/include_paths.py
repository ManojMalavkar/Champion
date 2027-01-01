"""T1.5a-MC-W F9/F10 include-path workflow (user approval 31 Dec 2026): ``localize_includes``.

Linux run #84: "edit that file and remove path because all files we are calling from local folder" - the user's
root deck named six include files by absolute /cae/... paths (one split over two lines with " +"); the files
had been copied next to the deck. The Model agent had to type six replacements by hand, one of them across a
continuation line.

``localize_includes(path)`` does this one change safely:

* reads the *INCLUDE cards of the named file like model_files does (not *INCLUDE_PATH*; the first data line of
  each card; a line ending in " +" continues on the next line; comment lines are skipped);
* for each file name with a folder, the proposed name is its last part; that file must exist in the deck's own
  folder and be readable under the current access (``scope.resolve_input``: no link, regular file) - if any
  target is missing or not authorized nothing is changed and every problem is listed;
* the edits are replace_lines of exactly the include's own lines (expected_text = the current lines), so all
  other bytes stay as they are; the change is made only by model_edit (exact diff, the user's approval,
  correction record, one /undo); ``dry_run`` only shows the plan and the diff;
* after an applied change the include tree is read again (model_files) and each include's resolved path and
  status is reported.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOOL = "localize_includes"
MAX_LINE = 80  # LS-DYNA file name line; longer names are split with " +"
_LINE = re.compile(rb"[^\n]*\n|[^\n]+\Z")


@dataclass
class Include:
    keyword: str
    start: int            # first file-name line (1-based)
    end: int              # last file-name line
    name: str             # joined file name
    lines: list[str]      # the current lines (no end of line)
    deck: str = ""        # the file the card is in (real path)


def includes(data: bytes) -> list[Include]:
    found: list[Include] = []
    keyword, lines, first, name = None, [], 0, ""
    for number, match in enumerate(_LINE.finditer(data), 1):
        raw = match.group(0)
        if raw[:1] == b"*":
            keyword = None
            upper = raw.split(None, 1)[0].decode("latin-1").upper() if raw.strip() else ""
            if upper.startswith("*INCLUDE") and not upper.startswith("*INCLUDE_PATH"):
                keyword, lines, first, name = upper, [], 0, ""
            continue
        if keyword is None or raw[:1] == b"$":
            continue
        line = raw.decode("latin-1").rstrip("\r\n")
        text = line.rstrip()
        if not text.strip():
            continue
        first = first or number
        lines.append(line)
        if text.endswith(" +"):
            name += text[:-2].strip()
            continue
        found.append(Include(keyword, first, number, (name + text.strip()).strip("'\""), lines))
        keyword = None
    return found


def local_lines(name: str) -> list[str]:
    if len(name) <= MAX_LINE:
        return [name]
    size = MAX_LINE - 2
    return [name[i:i + size] + " +" for i in range(0, len(name) - size, size)] + [name[len(name) // size * size:]]


def plan(context: Any, deck: Path, kinds: list[str] | None = None
         ) -> tuple[list[tuple[Include, str, Path]], list[str], list[str]]:
    """(changes [(include, new name, local real path)], problems, already local names). ``kinds`` receives one
    of MISSING / UNAUTHORIZED / OTHER per problem (for the include-validation summary)."""
    kinds = kinds if kinds is not None else []
    from champion.policy.scope import PolicyDenied, resolve_input

    changes, problems, local = [], [], []
    for inc in includes(deck.read_bytes()):
        if "/" not in inc.name and not inc.name.startswith("~"):
            local.append(inc.name)
            continue
        base = inc.name.rstrip("/").rsplit("/", 1)[-1]
        if not base or " " in base:
            problems.append(f"line {inc.start}: {inc.name}: no usable file name")
            kinds.append(OTHER)
            continue
        wanted = deck.parent / base
        try:
            real = resolve_input(context.level, context.working_directory, str(wanted),
                                 max_bytes=context.config.get("files.max_model_bytes"))
        except (PolicyDenied, OSError) as exc:
            found = wanted.exists() or wanted.is_symlink()
            reason = str(exc) if found else "not found in the deck's folder"
            problems.append(f"line {inc.start}: {base}: {reason} ({wanted})")
            kinds.append(MISSING if not found else UNAUTHORIZED if isinstance(exc, PolicyDenied) else OTHER)
            continue
        inc.deck = os.path.realpath(deck)
        changes.append((inc, base, Path(real)))
    return changes, problems, local


MISSING, UNAUTHORIZED, OTHER = "missing", "unauthorized", "other"
NOTICE_KEY = "include-validation"


def validation_lines(deck: Path, *, checked: int, resolved: int, missing: int, unauthorized: int, other: int,
                     status: str, basis: str) -> list[str]:
    """The trusted include-validation summary (application-generated; never taken from an LLM answer)."""
    return [f"Include validation (application-checked): {deck}",
            f"  include references checked: {checked} ({basis})",
            f"  resolved: {resolved}",
            f"  missing: {missing}",
            f"  unauthorized: {unauthorized}",
            f"  other problems: {other}",
            f"  overall status: {status}"]


def tree_counts(context: Any, root: str, deck: Path) -> dict[str, int]:
    """Counts over the *INCLUDE entries of ``deck`` in the include tree read now (model_files statuses)."""
    from champion.specialists.pydyna.model_files import DENIED, MISSING as TREE_MISSING, OK, model_tree

    real = os.path.realpath(deck)
    entries = [f for f in model_tree(context, root) if f.included_by and os.path.realpath(f.included_by) == real]
    counts = {"checked": len(entries), "resolved": sum(f.status == OK for f in entries),
              "missing": sum(f.status == TREE_MISSING for f in entries),
              "unauthorized": sum(f.status == DENIED for f in entries)}
    counts["other"] = counts["checked"] - counts["resolved"] - counts["missing"] - counts["unauthorized"]
    return counts


def _notice(context: Any, lines: list[str]) -> None:
    from champion.core.requests import remember_result_notices

    remember_result_notices(context, NOTICE_KEY, lines)


def _span(inc: Include) -> str:
    return f"line {inc.start}" if inc.start == inc.end else f"lines {inc.start}-{inc.end}"


def recheck(context: Any, root: str, changes: list[tuple[Include, str, Path]]) -> list[str]:
    from champion.specialists.pydyna.model_files import OK, model_tree

    tree = model_tree(context, root)
    lines, good = [], 0
    deck = str(changes[0][0].deck) if changes else ""
    for inc, base, real in changes:  # by name and including file: a joined " +" name shifts the later lines
        hits = [f for f in tree if f.name == base and os.path.realpath(f.included_by or "/") == deck]
        hit = hits[0] if hits else None
        ok = hit is not None and hit.status == OK and os.path.realpath(hit.path) == str(real)
        good += ok
        status = "ok" if ok else (f"{hit.status} {hit.path}" if hit else "not found in the include tree")
        lines.append(f"  {base} -> {real if ok else (hit.path if hit else '?')} ({status})")
    return [f"Include recheck: {good} of {len(changes)} include(s) resolve to the local files", *lines]


def make_localize_includes_tool(model_edit: Any) -> Any:
    from agents import RunContextWrapper, function_tool

    from champion.policy.blocked_edits import PRECONDITION
    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.specialists.pydyna.guard import target
    from champion.specialists.pydyna.model_edit import blocked, problem

    if not has_rule(TOOL):
        register(ToolRule(TOOL, "write", "Make the *INCLUDE file names of a named model deck local (via model_edit)"))

    async def localize_includes(ctx: RunContextWrapper, path: str, dry_run: bool = False) -> str:
        """Use when the user asks to remove the folders from the *INCLUDE file names of a model file because the
        included files are now in the deck's own folder. Lists every *INCLUDE name (continuation lines with
        " +" included), checks that each local file exists and is readable, then changes ONLY those lines with
        model_edit (exact diff, the user's approval, correction record, /undo) and re-checks the include tree.
        Never type these replacements with model_edit yourself and never suggest shell commands.

        Args:
            path: the model file the user named (as registered by Champion).
            dry_run: true shows the plan and the diff and changes nothing.
        """
        context = ctx.context
        reason = problem(context, path)
        if reason:
            _deny(context, path, reason)
            blocked(context, TOOL, path, reason)
            return f"BLOCKED: {reason}"
        deck = target(context, path)
        kinds: list[str] = []
        changes, problems, local = plan(context, deck, kinds)
        before = dict(checked=len(changes) + len(problems), resolved=len(changes), missing=kinds.count(MISSING),
                      unauthorized=kinds.count(UNAUTHORIZED), other=kinds.count(OTHER),
                      basis=f"names with a folder, local target in the deck's folder; already local, not "
                            f"changed: {len(local)}")
        if problems:
            _notice(context, validation_lines(deck, **before, status="FAILED - nothing was changed"))
            reason = (f"{len(problems)} include target(s) of {deck.name} are not usable local files; nothing was "
                      "changed: " + "; ".join(problems))
            _deny(context, path, reason)
            blocked(context, TOOL, str(deck), reason, kind=PRECONDITION)  # R6: no other route may make this change
            return f"BLOCKED: {reason}"
        if not changes:
            root = str(deck if str(deck) in context.recent_model_files else context.recent_model_files[-1])
            counts = tree_counts(context, root, deck)
            state = "PASSED" if counts["resolved"] == counts["checked"] else "FAILED"
            _notice(context, validation_lines(deck, **counts, basis="include tree read now",
                                              status=f"{state} - already local, nothing to change"))
            return f"{deck.name}: all {len(local)} *INCLUDE file name(s) are already local; nothing to change."
        import hashlib

        edits = [{"operation": "replace_lines", "start_line": inc.start, "end_line": inc.end,
                  "expected_text": "\n".join(inc.lines), "new_text": "\n".join(local_lines(base))}
                 for inc, base, _ in changes]
        args = {"path": str(deck), "edits": edits, "expected_sha256": hashlib.sha256(deck.read_bytes()).hexdigest(),
                "dry_run": bool(dry_run), "source_run": None}
        head = [f"{deck}: {len(changes)} include name(s) to change (already local: {len(local)}):",
                *(f"  {_span(inc)} {inc.keyword}: {inc.name} -> {base} (local file {real})"
                  for inc, base, real in changes)]
        raw = json.dumps(args)
        result = str(await model_edit.on_invoke_tool(ctx, raw))
        tail = []
        if result.startswith("Edited ") and not dry_run:
            root = str(deck if str(deck) in context.recent_model_files else context.recent_model_files[-1])
            tail = recheck(context, root, changes)
            counts = tree_counts(context, root, deck)
            good = tail[0].startswith(f"Include recheck: {len(changes)} of {len(changes)} ")
            state = "PASSED" if good and counts["resolved"] == counts["checked"] else "FAILED"
            number = re.search(r"Change #(\d+)", result)
            done = f"change #{number.group(1)} applied" if number else "change applied"
            _notice(context, validation_lines(deck, **counts, basis="include tree read again after the change",
                                              status=f"{state} - {done}; /undo takes it back"))
        else:
            why = "dry run" if dry_run else "model_edit did not change the file (declined or refused)"
            _notice(context, validation_lines(deck, **before, status=f"NOT CHANGED - {why}"))
        return "\n".join([*head, "", result, *tail])

    localize_includes.__annotations__["ctx"] = RunContextWrapper
    return function_tool(localize_includes, name_override=TOOL)


def _deny(context: Any, path: str, reason: str) -> None:
    audit = getattr(context, "audit", None)
    if audit is not None:
        audit.record(tool=TOOL, arguments={"path": path}, access_level=context.level.name, decision="deny",
                     reason=f"{TOOL}: {reason}", agent="Model")
