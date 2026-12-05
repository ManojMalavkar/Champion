"""T1.2.5: deck checks of a PyDyna script (static, nothing is run), added to check_pydyna_script.

Linux runs 28-29 Nov 2026 (shell-part request): the Code model wrote a shell element with only two
distinct nodes (n1..n4 = 1, 2, 2, 2) and added *CONTROL_TERMINATION, *DATABASE_ keywords and a deck
title that the user never asked for. The API check (api_check.py) cannot see either.

* error ``degenerate-shell``: a row of ``ElementShell(elements=pd.DataFrame({...}))`` with literal
  node lists has fewer than 3 distinct non-zero nodes (n3 == n4 is a triangle and is fine).
* warning ``not-requested``: a ``Control...`` or ``Database...`` keyword class, or ``deck.title``,
  that the user's request does not name (its keyword name, its last word such as "termination" or
  "glstat", "control" / "database" / "output", or "title"). Skipped when there is no request.
"""

from __future__ import annotations

import ast
import re

from champion.specialists.pydyna.api_check import ERROR, WARNING, Issue

NODE_COLUMNS = ("n1", "n2", "n3", "n4")
FAMILY_WORDS = {"Control": ("control",), "Database": ("database", "output", "outputs")}
# a "skeleton" (the deck_skeleton template) is the control and output frame itself
FRAME_WORDS = re.compile(r"(?i)\bskeleton\b")
NOTE = (" Deck checks (T1.2.5): shell elements with fewer than 3 distinct nodes; *CONTROL_ and *DATABASE_ "
        "keywords and deck.title that the user's request does not name.")


def keyword_name(class_name: str) -> str:
    """ControlTermination -> *CONTROL_TERMINATION; DatabaseBinaryD3Plot -> *DATABASE_BINARY_D3PLOT."""
    return "*" + "_".join(re.split(r"(?<=[a-z])(?=[A-Z])", class_name)).upper()


def _literal(node: ast.AST):
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def _class_name(func: ast.AST) -> str | None:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _frame_columns(node: ast.AST) -> dict | None:
    """The literal dict of ``pd.DataFrame({...})`` / ``DataFrame({...})`` / ``DataFrame(data={...})``."""
    if not isinstance(node, ast.Call) or _class_name(node.func) != "DataFrame":
        return None
    data = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "data"), None)
    if not isinstance(data, ast.Dict):
        return None
    columns = {}
    for key, value in zip(data.keys, data.values):
        name = _literal(key) if key is not None else None
        if isinstance(name, str):
            columns[name.lower()] = _literal(value)
    return columns


def _shell_issues(call: ast.Call) -> list[Issue]:
    frame = next((k.value for k in call.keywords if k.arg == "elements"), call.args[0] if call.args else None)
    columns = _frame_columns(frame) if frame is not None else None
    if not columns:
        return []
    lists = [columns.get(name) for name in NODE_COLUMNS]
    if not all(isinstance(nodes, (list, tuple)) for nodes in lists[:2]):
        return []
    rows = max(len(nodes) for nodes in lists if isinstance(nodes, (list, tuple)))
    eids = columns.get("eid") if isinstance(columns.get("eid"), (list, tuple)) else None
    issues = []
    for row in range(rows):
        nodes = [nodes[row] for nodes in lists if isinstance(nodes, (list, tuple)) and row < len(nodes)]
        if not all(isinstance(n, int) and not isinstance(n, bool) for n in nodes):
            continue
        distinct = {n for n in nodes if n != 0}
        if len(distinct) < 3:
            label = f"eid {eids[row]}" if eids and row < len(eids) else f"row {row + 1}"
            issues.append(Issue(call.lineno, call.col_offset, ERROR, "degenerate-shell",
                                f"*ELEMENT_SHELL {label} has {len(distinct)} distinct node(s) "
                                f"(n1..n4 = {', '.join(map(str, nodes))}); a shell needs at least 3 "
                                "(4 for a quad, n3 = n4 for a triangle)"))
    return issues


def _named(request: str, class_name: str) -> bool:
    text = request.lower()
    name = keyword_name(class_name)
    words = name[1:].lower().split("_")
    family = FAMILY_WORDS.get(class_name[:7] if class_name.startswith("Control") else class_name[:8], ())
    return (bool(FRAME_WORDS.search(request)) or name.lower() in text or name[1:].lower() in text or class_name.lower() in text
            or any(re.search(rf"\b{re.escape(w)}\b", text) for w in (*family, words[-1])))


def deck_issues(text: str, request: str) -> list[Issue]:
    """The T1.2.5 issues of one script (it parses; check_source reported syntax errors already)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    issues, seen = [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _class_name(node.func)
            if name == "ElementShell":
                issues.extend(_shell_issues(node))
            elif (request and name and name.startswith(("Control", "Database")) and len(name) > 8
                  and name not in seen and not _named(request, name)):
                seen.add(name)
                issues.append(Issue(node.lineno, node.col_offset, WARNING, "not-requested",
                                    f"{keyword_name(name)} ({name}) is not in the user's request; remove it "
                                    "unless the user asked for it"))
        elif isinstance(node, ast.Assign) and request and "title" not in seen:
            if any(isinstance(t, ast.Attribute) and t.attr == "title" for t in node.targets) \
                    and not re.search(r"(?i)\btitle\b", request) and not FRAME_WORDS.search(request):
                seen.add("title")
                issues.append(Issue(node.lineno, node.col_offset, WARNING, "not-requested",
                                    "deck.title (*TITLE) is not in the user's request; remove it unless the user "
                                    "asked for a title"))
    return sorted(issues, key=lambda i: (i.line, i.column))


def add_deck_issues(result: dict, text: str, request: str) -> dict:
    """check_source's result with the deck issues added (counts and ok updated)."""
    if any(i.get("code") == "syntax" for i in result.get("issues", [])):
        return result
    extra = [i.as_dict() for i in deck_issues(text, request or "")]
    issues = sorted([*result["issues"], *extra], key=lambda i: (i["line"], i["column"]))
    errors = sum(1 for i in issues if i["severity"] == ERROR)
    return {**result, "ok": not issues, "errors": errors, "warnings": len(issues) - errors, "issues": issues,
            "note": result["note"] + NOTE}
