"""PyDyna tools (track T1): the tools of the old PyDyna_Agent on Champion's tool guard.

=========================  ==================  ==================================
Tool                       Sub-agent           Data
=========================  ==================  ==================================
lookup_api                 Keyword, Code       installed ansys-dyna-core (api_catalog.py)
check_pydyna_script        Code                a script (file or text) + installed package (api_check.py)
lookup_dpf_api             DPF-Post, DPF-Core  installed ansys-dpf-post + ansys-dpf-core (dpf_catalog.py)
dpf_template               DPF-Post, DPF-Core  checked PyDPF starter scripts (dpf_templates.py, T1.3.1)
find_dpf_operators         DPF-Post, DPF-Core  DPF operators of the installed ansys-dpf-core
check_dpf_script           DPF-Post, DPF-Core  a script (file or text) + installed DPF packages
lookup_keyword             Keyword, Code       keyword JSONL (records.py, merged)
keyword_fields             Keyword             keyword JSONL; fixed fields table, Keyword's answer (T1.1.2)
validate_keyword_params    Keyword             keyword JSONL
search_keyword             Keyword             ``lsdyna_keywords`` (+ category)
search_pydyna_api          Code                ``pydyna_api``
search_pydpf_post          DPF-Post            ``pydpf_post``
search_pydpf_core          DPF-Core            ``pydpf_core`` in its own database folder
pydyna_template            Code                checked starter scripts as text (templates.py)
=========================  ==================  ==================================

T1.2 (user, 28 Nov 2026): the Code sub-agent also has the core tools ``file_create``,
``file_write``, ``file_edit`` (right ``edit``: working folder, access levels, ``/changes``,
``/undo``) and ``code_check`` (right ``read``, compiles, runs nothing); there is no PyDyna write
tool. It writes scripts and checks them; it never runs them (T1.4, after M3). For that sub-agent
only, ``guard.py`` wraps the three write tools and the two validators (same names): ``.py`` output
paths only, no names that shadow a module, nothing in Champion's own package, and a code-enforced
stop after three failed correction cycles or when a correction makes no progress.

``get_material_model`` and ``get_contact_type`` of the old agent only put
"material model" / "contact algorithm" in front of the query (user decision
21 Nov 2026): here ``search_keyword`` has a real ``category`` filter instead
(``material``, ``contact``, ...).

``check_pydyna_script`` and ``check_dpf_script`` check script text at every access level; given a path, it reads
that one ``.py`` file only through the path policy with right ``read`` (``check_path``, as
``code_check``: blocked at a level without read, sensitive files and symbolic links
refused). It never runs or imports the script. Every tool has a policy entry with right
``none``; apart from that one file, a tool reads only Champion's own
PyDyna knowledge base (paths from the config) or the files of the ansys-dyna-core
package installed in Champion's Python (``lookup_api``, parsed, never imported or
run), never the user's files, and sends nothing out. Lookups and checks return JSON text
with sources (keyword record ``sources``, package version and source file); the four
search tools return M1's text (id, score = 1 - distance, raw distance, source, chunk).

T1.1 (M1): the four search tools are built by ``champion.knowledge.tools.make_search_tool``
on the collections declared in ``KNOWLEDGE`` (same tool names as before); M1 opens the
stores read-only, embeds offline and checks manifests. Paths: ``pydyna.knowledge_root``
(default ``<project>/knowledge/pydyna``) with ``knowledge-base`` and, since CR-4, Champion's
own stores ``index`` (``lsdyna_keywords``, ``pydyna_api``, ``pydpf_post``) and
``index_dpf_core`` (``pydpf_core``). All four are built from the knowledge-base JSONL with
``champion kb build --agent pydyna`` (records from ``records.py``). The old Chroma folders
``vector_db`` and ``vector_db_dpf_core`` stay as backups and are never opened. The old keys
``pydyna.database_path``, ``pydyna.dpf_core_database_path`` and
``pydyna.keyword_reference_path`` still work for the keyword lookups; for a search they must
match the root's layout.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import stat
import threading
from pathlib import Path
from typing import Any

from agents import RunContextWrapper, function_tool

from champion.core.config import Config
from champion.core.context import ChampionContext
from champion.knowledge.registry import Document, KnowledgeCollection, KnowledgeSpec, register_knowledge
from champion.knowledge.root import KnowledgeError, resolve_root
from champion.knowledge.tools import make_search_tool
from champion.policy.scope import check_path, open_no_symlinks
from champion.policy.tool_policy import ToolRule, register
from champion.specialists.pydyna import api_catalog, api_check, dpf_catalog, guard
from champion.specialists.pydyna.dpf_run import run_dpf_script
from champion.specialists.pydyna import records as rec
from champion.specialists.pydyna import templates as tpl
from champion.execution.scripts import Finding, default_reviewer, host_python, make_script_tool
from champion.tools.checks import code_check
from champion.tools.edit import file_create, file_edit, file_write
from champion.tools.filesystem import file_hash, filesystem_read
from champion.tools.guard import ToolError, run_guarded

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
STORE = "index"  # lsdyna_keywords, pydyna_api, pydpf_post (CR-4)
DPF_CORE_STORE = "index_dpf_core"  # pydpf_core in its own store folder (user, 24 Nov 2026)


def _m1(documents):
    """``records.py`` documents as M1 ``Document``s (M1 builds the collection from them)."""
    def build(kb_dir):
        return [Document(d.id, d.text, d.metadata) for d in documents(kb_dir)]
    return build


_keyword_documents = _m1(rec.keyword_documents)
_api_documents = _m1(rec.api_documents)
_post_documents = _m1(rec.dpf_post_documents)
_core_documents = _m1(rec.dpf_core_documents)

KNOWLEDGE = register_knowledge(KnowledgeSpec("pydyna", (
    KnowledgeCollection(rec.KW_COLLECTION, EMBED_MODEL, database=STORE,
                        documents=_keyword_documents, files=rec.keyword_files),
    KnowledgeCollection(rec.API_COLLECTION, EMBED_MODEL, database=STORE,
                        documents=_api_documents, files=rec.api_files,
                        keep=lambda hit: rec.keep_api_path(hit.source)),
    KnowledgeCollection(rec.DPF_POST_COLLECTION, EMBED_MODEL, database=STORE,
                        documents=_post_documents, files=rec.dpf_post_files,
                        keep=lambda hit: rec.keep_code_path(hit.source)),
    KnowledgeCollection(rec.DPF_CORE_COLLECTION, EMBED_MODEL, database=DPF_CORE_STORE,
                        documents=_core_documents, files=rec.dpf_core_files,
                        keep=lambda hit: rec.keep_code_path(hit.source)),
), config_section="pydyna"))

MAX_SCRIPT_BYTES = 1024 * 1024

for _rule in (
    ToolRule("lookup_api", "none", "Exact PyDyna (ansys-dyna-core) API record from the installed package"),
    # right none: code text needs no access; a path goes through check_path(..., "read")
    ToolRule("check_pydyna_script", "none",
             "Check a PyDyna script against the installed ansys-dyna-core API (nothing is run)"),
    ToolRule("lookup_dpf_api", "none", "Exact PyDPF-Post / PyDPF-Core API or DPF operator record from the installed packages"),
    ToolRule("find_dpf_operators", "none", "Find DPF operators of the installed ansys-dpf-core by words"),
    # right none: code text needs no access; a path goes through check_path(..., "read")
    ToolRule("check_dpf_script", "none",
             "Check a PyDPF script against the installed ansys-dpf-post / ansys-dpf-core API (nothing is run)"),
    ToolRule("lookup_keyword", "none", "Full record of one LS-DYNA keyword from the PyDyna knowledge base"),
    ToolRule("keyword_fields", "none", "Fields table of one LS-DYNA keyword, built by Champion from the knowledge base"),
    ToolRule("validate_keyword_params", "none", "Check keyword card parameters against the PyDyna knowledge base"),
    # right none: returns text kept in Champion's code (templates.py); reads no file
    ToolRule("pydyna_template", "none", "Checked PyDyna starter script (offline Deck API) as text"),
    ToolRule("dpf_template", "none", "Checked PyDPF starter script (LS-DYNA binout readers) as text"),
):
    register(_rule)

TEMPLATE_NOTE = ("Change the template for the request; check the text with check_pydyna_script (code=...) before "
                 "writing; write it with file_create; then code_check and check_pydyna_script (path=...) on the "
                 "file. Never run it.")


def template_result(name: str | None) -> str:
    """The template list (no name) or one template with its code, as JSON text."""
    if not (name or "").strip():
        return _json({"templates": tpl.listing(), "not_yet": list(tpl.LATER), "note": TEMPLATE_NOTE})
    try:
        found = tpl.get(name)
    except KeyError as exc:
        raise ToolError(str(exc.args[0])) from None
    except tpl.TemplateChanged as exc:
        raise ToolError(str(exc)) from None
    try:
        installed: str | None = api_catalog.installed_package()[1]
    except api_catalog.CatalogError:
        installed = None
    return _json({"name": found.name, "title": found.title, "keywords": list(found.keywords),
                  "api": "offline ansys.dyna.core Deck and keywords (no server, no DynaMech)",
                  "api_names": list(found.api_names), "sha256": found.sha256, "provenance": found.provenance,
                  "checked_with": [f"ansys-dyna-core {v}" for v in found.checked_with],
                  "compatibility": tpl.compatibility(installed),
                  "checked": "check_pydyna_script: no error and no warning (Champion tests)",
                  "code": found.code, "note": TEMPLATE_NOTE})


DPF_TEMPLATE_NOTE = ("Change only what the request asks (BINOUT, the energies, the output); check the text with "
                     "check_dpf_script (code=...) and give it with its sources. Champion cannot run it (it needs "
                     "a DPF server); the user runs it.")


def dpf_template_result(name: str | None) -> str:
    """T1.3.1: the PyDPF template list (no name) or one template with its code, as JSON text."""
    from champion.specialists.pydyna import dpf_templates as dtpl
    if not (name or "").strip():
        return _json({"templates": dtpl.listing(), "not_available": dict(dtpl.NOT_AVAILABLE),
                      "note": DPF_TEMPLATE_NOTE})
    try:
        found = dtpl.get(name)
    except KeyError as exc:
        raise ToolError(str(exc.args[0])) from None
    except tpl.TemplateChanged as exc:
        raise ToolError(str(exc)) from None
    try:
        installed: str | None = dpf_catalog.dpf_catalog_for().core.version
    except api_catalog.CatalogError:
        installed = None
    compatibility = ("ansys-dpf-core is not installed: the script cannot be checked" if installed is None else
                     f"checked with the installed ansys-dpf-core {installed}" if installed in found.checked_with
                     else f"checked with ansys-dpf-core {', '.join(found.checked_with)}, installed {installed}: "
                          "check_dpf_script on the text decides")
    return _json({"name": found.name, "title": found.title, "operators": list(found.operators),
                  "sha256": found.sha256, "provenance": found.provenance,
                  "checked_with": [f"ansys-dpf-core {v}" for v in found.checked_with],
                  "compatibility": compatibility, "checked": "check_dpf_script and code_check clean (Champion tests)",
                  "not_available": dict(dtpl.NOT_AVAILABLE), "code": found.code, "note": DPF_TEMPLATE_NOTE})


# ---------------------------------------------------------------- paths and data

def database_path(config: Config) -> Path:
    value = config.get("pydyna.database_path")
    return Path(value) if value else resolve_root(config, "pydyna").db_dir(STORE)


def dpf_core_database_path(config: Config) -> Path:
    """The ``pydpf_core`` store: its own folder next to the main one."""
    value = config.get("pydyna.dpf_core_database_path")
    return Path(value) if value else database_path(config).parent / DPF_CORE_STORE


def knowledge_base_path(config: Config) -> Path:
    value = config.get("pydyna.keyword_reference_path")
    return Path(value).parent if value else resolve_root(config, "pydyna").kb_dir


_KEYWORDS: dict[Path, tuple[tuple, dict, dict]] = {}
_KEYWORDS_LOCK = threading.Lock()


def _signature(kb_dir: Path) -> tuple:
    files = [*rec.keyword_schema_files(kb_dir), kb_dir / rec.KW_REF_FILE]
    return tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in files if p.is_file())


def keywords(config: Config) -> tuple[dict, dict]:
    """``(records, index)`` of the knowledge base, read again only when a keyword file changed."""
    kb_dir = knowledge_base_path(config).resolve()
    signature = _signature(kb_dir)
    if not signature:
        raise ToolError(f"no keyword files in {kb_dir} (keyword_schema.jsonl, keyword_reference.jsonl); "
                        "set pydyna.keyword_reference_path in the config")
    with _KEYWORDS_LOCK:
        cached = _KEYWORDS.get(kb_dir)
        if cached is None or cached[0] != signature:
            try:
                records = rec.load_keywords(kb_dir)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
            cached = (signature, records, rec.keyword_index(records))
            _KEYWORDS[kb_dir] = cached
        return cached[1], cached[2]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- the work (testable without the SDK)

def api_record(catalog: api_catalog.Catalog, name: str) -> str:
    try:
        return _json(catalog.lookup(name))
    except api_catalog.CatalogError as exc:
        raise ToolError(str(exc)) from None


def _read_script(context: ChampionContext, path: str) -> tuple[str, str]:
    target = check_path(context.level, context.working_directory, path, "read")
    if target.suffix.lower() != ".py":
        raise ToolError(f"{target} is not a Python file (.py)")
    try:
        fd = open_no_symlinks(target, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        raise ToolError(f"{target} does not exist") from None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ToolError(f"{target} is not a regular file")
        if info.st_size > MAX_SCRIPT_BYTES:
            raise ToolError(f"{target} is larger than {MAX_SCRIPT_BYTES // 1024} KB")
        data = stream.read(MAX_SCRIPT_BYTES + 1)
    try:
        return data.decode("utf-8"), str(target)
    except UnicodeDecodeError as exc:
        raise ToolError(f"{target} is not UTF-8 (byte {exc.start})") from None


def script_path(path: str | None) -> str | None:
    """T1.2.3 (Linux, 29 Nov 2026: {"code": ..., "path": ""} was refused twice): for the check tools,
    where path and code are alternatives, a path of only whitespace is no path. Only here: tools that
    need a path (file_create, file_write, file_edit ...) still refuse an empty one."""
    if isinstance(path, str):
        return path.strip() or None
    return path


def script_code(code: str | None) -> str | None:
    """T1.2.4 (Linux, 29 Nov 2026: {"code": "", "path": "shell_part.py"} was refused three times as
    "not both"): for the check tools, code of only whitespace is no code, like an empty path."""
    if isinstance(code, str):
        return code if code.strip() else None
    return code


def script_check(context: ChampionContext, catalog, path: str | None = None, code: str | None = None,
                 deck_rules: bool = False) -> str:
    """JSON result of the API check of one script (PyDyna or DPF catalog), given as a file path or as text."""
    path, code = script_path(path), script_code(code)
    if path is None and code is None:
        raise ToolError("give path (a .py file in the working folder) or code (the script text): both are empty")
    if path is not None and code is not None:
        raise ToolError("give either path (a .py file in the working folder) or code (the script text), not both")
    if code is not None:
        if len(code.encode("utf-8")) > MAX_SCRIPT_BYTES:
            raise ToolError(f"code is larger than {MAX_SCRIPT_BYTES // 1024} KB")
        text, name = code, "<code>"
    else:
        text, name = _read_script(context, path)
    result = api_check.check_source(catalog, text, name)
    if deck_rules:  # T1.2.5: PyDyna scripts only
        from champion.specialists.pydyna.deck_check import add_deck_issues
        result = add_deck_issues(result, text, getattr(context, "user_request", "") or "")
    return _json(result)


def installed_catalog() -> api_catalog.Catalog:
    try:
        return api_catalog.catalog_for()
    except api_catalog.CatalogError as exc:
        raise ToolError(str(exc)) from None


def installed_dpf_catalog() -> dpf_catalog.DpfCatalog:
    try:
        return dpf_catalog.dpf_catalog_for()
    except api_catalog.CatalogError as exc:
        raise ToolError(str(exc)) from None


def dpf_operators(catalog: dpf_catalog.DpfCatalog, query: str, lsdyna: bool = False, category: str | None = None,
                  n_results: int = 10) -> str:
    if isinstance(n_results, bool) or not isinstance(n_results, int) or not 1 <= n_results <= dpf_catalog.MAX_OPERATORS:
        raise ToolError(f"n_results must be a whole number from 1 to {dpf_catalog.MAX_OPERATORS}")
    try:
        hits = catalog.find_operators(query, lsdyna, category or None, n_results)
    except api_catalog.CatalogError as exc:
        raise ToolError(str(exc)) from None
    return _json({"package": dpf_catalog.CORE_DISTRIBUTION, "version": catalog.core.version, "operators": hits,
                  "note": "Exact word match on operator names and descriptions; lookup_dpf_api gives the pins."})


NO_UNIT = "not in the data"  # T1.1.1: a missing unit is said, not left for the model to fill in


def lookup(config: Config, keyword_name: str) -> str:
    records, index = keywords(config)
    name = rec.normalize_keyword(keyword_name)
    record = index.get(name)
    if record is None:
        close = difflib.get_close_matches(name, list(records), n=5, cutoff=0.75)
        hint = f" Close names: {', '.join(close)}." if close else " Use search_keyword to find it."
        raise ToolError(f"keyword {name} is not in the PyDyna knowledge base.{hint}")
    result = {key: record[key] for key in ("keyword", "aliases", "category", "description", "parameters", "sources")
              if key in record}
    if isinstance(result.get("parameters"), dict):  # the stored record is not changed
        result["parameters"] = {field: {**spec, "unit": spec.get("unit") or NO_UNIT} if isinstance(spec, dict) else spec
                                for field, spec in result["parameters"].items()}
    if name != record["keyword"]:
        result["found_as_alias"] = name
    return _json(result)


FIELD_COLUMNS = ("Field", "Card", "Type", "Default", "Unit", "Limits", "Required", "Meaning")
FIELDS_NOTE = (f"Units only from the knowledge base; \"{NO_UNIT}\" means the record has no unit for that field. "
               "Table built by Champion from the record (no model wrote it).")


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return " ".join(text.replace("|", "/").split())


def _limits(spec: dict) -> str:
    low, high = spec.get("min"), spec.get("max")
    if low is not None and high is not None:
        return f"{low} .. {high}"
    return f">= {low}" if low is not None else f"<= {high}" if high is not None else ""


MEANING_CHARS = 60  # T1.1.2.1: a longer meaning is cut with "..." so every row stays short
DESCRIPTION_CHARS = 200


def _meaning(text: str, limit: int = MEANING_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _render(record: dict, rows: list[list[str]], columns: tuple[str, ...], note: str) -> str:
    widths = [max(len(c), *(len(r[i]) for r in rows)) if rows else len(c) for i, c in enumerate(columns)]

    def line(cells) -> str:
        return "| " + " | ".join(cell.ljust(width) for cell, width in zip(cells, widths)) + " |"

    aliases = ", ".join(record.get("aliases") or []) or "none in the data"
    head = [f"Keyword: {record['keyword']}", f"Aliases: {aliases}"]
    if record.get("found_as_alias"):
        head.append(f"Asked as: {record['found_as_alias']} (an alias of {record['keyword']})")
    head += [f"Category: {_cell(record.get('category')) or 'not in the data'}",
             f"Description: {_meaning(_cell(record.get('description')), DESCRIPTION_CHARS) or 'not in the data'}",
             f"Sources (whole record): {', '.join(record.get('sources') or []) or 'not in the data'}"]
    table = [line(columns), line(["-" * w for w in widths]), *(line(r) for r in rows)] if rows else [
        "No fields in the data for this keyword."]
    return "\n".join([*head, "", *table, "", note]) + "\n"


def fields_table(config: Config, keyword_name: str) -> str:
    """T1.1.2 (Linux 29 Nov 2026: the Keyword answer came as CSV, without the alias): the fields of one
    keyword in a fixed plain-text form built here from lookup(): keyword, aliases, category, sources,
    then one aligned table row per field in the record's order. The Keyword agent stops at this tool
    (stop_at_tools), so this text is its answer byte for byte.

    T1.1.2.1 (Linux 29 Nov 2026: the real *MAT_024 table was 12000+ characters, cut by
    execution.max_output_chars; PyDyna asked again and Champion rewrote both answers): a meaning is cut
    to MEANING_CHARS; if the text is still too long the Meaning column is left out; if even that is too
    long it is an error (never a cut table)."""
    record = json.loads(lookup(config, keyword_name))
    params = record.get("parameters") if isinstance(record.get("parameters"), dict) else {}
    rows = []
    for field, spec in params.items():
        spec = spec if isinstance(spec, dict) else {}
        required = {True: "yes", False: "no"}.get(spec.get("required"), "")
        rows.append([_cell(field), _cell(spec.get("card")), _cell(spec.get("type")), _cell(spec.get("default")),
                     _cell(spec.get("unit") or NO_UNIT), _cell(_limits(spec)), required,
                     _meaning(_cell(spec.get("description")))])
    limit = int(config.get("execution.max_output_chars"))
    full = _render(record, rows, FIELD_COLUMNS, FIELDS_NOTE + f" Meanings longer than {MEANING_CHARS} characters "
                   "end with \"...\" (lookup_keyword has the full text).")
    if len(full) <= limit:
        return full
    short = _render(record, [r[:-1] for r in rows], FIELD_COLUMNS[:-1], FIELDS_NOTE + " The Meaning column is "
                    f"left out to stay within execution.max_output_chars ({limit}); lookup_keyword has it.")
    if len(short) <= limit:
        return short
    raise ToolError(f"the fields table of {record['keyword']} has {len(short)} characters, more than "
                    f"execution.max_output_chars ({limit}); use lookup_keyword")


def validate(config: Config, keyword_name: str, parameters: str) -> str:
    try:
        values = json.loads(parameters)
    except json.JSONDecodeError as exc:
        raise ToolError(f"parameters must be a JSON object, for example {{\"RO\": 7.85e-9}} ({exc.msg})") from None
    if not isinstance(values, dict):
        raise ToolError("parameters must be a JSON object of field name -> value")
    _, index = keywords(config)
    name = rec.normalize_keyword(keyword_name)
    record = index.get(name)
    if record is None:
        raise ToolError(f"keyword {name} is not in the PyDyna knowledge base")
    return _json(rec.check_params(record, values))


def keyword_category(config: Config, category: str | None) -> str | None:
    """The category in lower case; an unknown one is an error that names the known ones (old behaviour)."""
    if category is None or not str(category).strip():
        return None
    category = str(category).strip().lower()
    records, _ = keywords(config)
    known = sorted({r.get("category", "") for r in records.values()} - {""})
    if category not in known:
        raise ToolError(f"unknown category {category}; known: {', '.join(known)}")
    return category


def check_search_paths(config: Config) -> None:
    """M1 searches ``pydyna.knowledge_root``; an old path key that points elsewhere is an error, not ignored."""
    root = resolve_root(config, "pydyna")
    expected = {"database_path": root.db_dir(STORE),
                "dpf_core_database_path": root.db_dir(DPF_CORE_STORE),
                "keyword_reference_path": root.kb_dir / rec.KW_REF_FILE}
    for key, path in expected.items():
        value = config.get(f"pydyna.{key}")
        if value and Path(value) != path:
            raise KnowledgeError(f"pydyna.{key} ({value}) does not match the M1 layout ({path}); set "
                                 "pydyna.knowledge_root and clear the old path keys")


# ---------------------------------------------------------------- tools

@function_tool
async def lookup_api(ctx: RunContextWrapper[ChampionContext], name: str) -> str:
    """Get the exact record of a PyDyna (ansys-dyna-core) name from the installed package, with its
    version and source file: a class (import line, methods with signatures, properties), a method or
    property (parameters, required or not, types, defaults, return type, docstring), or a keyword
    class (every card in order with Python field names, types, positions, widths, defaults,
    descriptions, options and curve links). Unknown names come back with close names.

    Args:
        name: For example "Deck", "Deck.import_file", "Mat024", "keywords.SectionShell", "*MAT_024" or "*MAT_024_TITLE".
    """
    return await run_guarded(ctx, "lookup_api", {"name": name}, lambda: api_record(installed_catalog(), name))


@function_tool
async def lookup_keyword(ctx: RunContextWrapper[ChampionContext], keyword_name: str) -> str:
    """Get the full record of one LS-DYNA keyword: category, description, aliases and every card
    field (type, card number, default, unit, limits, required) with its sources.

    Args:
        keyword_name: Exact keyword or alias, with or without *, for example "*MAT_024" or "MAT_PIECEWISE_LINEAR_PLASTICITY".
    """
    arguments = {"keyword_name": keyword_name}
    return await run_guarded(ctx, "lookup_keyword", arguments, lambda: lookup(ctx.context.config, keyword_name))


FIELDS_WORDS = re.compile(r"(?i)\b(fields?|cards?|units?|parameters?|params)\b")
# T1.1.3: words of other requests (code, checks, choices, values): those stay with the models
OTHER_WORDS = re.compile(r"(?i)\b(write|create|build|make|generate|script|code|python|deck|check|validate|verify|"
                         r"compare|which|recommend|choose|values?|set|change|edit|explain|why|how|difference)\b")
KEYWORD_NAME = re.compile(r"\*[A-Za-z][A-Za-z0-9_]*[A-Za-z0-9]")


def fields_request(message: str) -> dict | None:
    """T1.1.3 / CR-15 (Linux 29 Nov 2026: Keyword chose lookup_keyword and wrote CSV): a request for the
    fields, cards, units or parameters of exactly one keyword named with * (and nothing else, see
    OTHER_WORDS) -> the arguments of keyword_fields, which Champion then runs with no model."""
    names = {name.upper() for name in KEYWORD_NAME.findall(message or "")}
    if len(names) != 1 or not FIELDS_WORDS.search(message) or OTHER_WORDS.search(message):
        return None
    return {"keyword_name": names.pop()}


@function_tool
async def keyword_fields(ctx: RunContextWrapper[ChampionContext], keyword_name: str) -> str:
    """The fields table of one LS-DYNA keyword (keyword, aliases, sources, then field, card, type,
    default, unit, limits, required, meaning), built by Champion from the knowledge base. Its result
    is your whole answer: Champion shows it to the user unchanged.

    Args:
        keyword_name: Exact keyword or alias, with or without *, for example "*MAT_024".
    """
    arguments = {"keyword_name": keyword_name}
    return await run_guarded(ctx, "keyword_fields", arguments, lambda: fields_table(ctx.context.config, keyword_name))


@function_tool
async def validate_keyword_params(ctx: RunContextWrapper[ChampionContext], keyword_name: str,
                                  parameters: str) -> str:
    """Check card parameters against an LS-DYNA keyword: missing required fields and wrong types
    are errors; unknown fields and values outside min/max are warnings.

    Args:
        keyword_name: Keyword or alias, for example "*MAT_024".
        parameters: JSON object of field name -> value, for example {"RO": 7.85e-9, "E": 210000.0, "PR": 0.3}.
    """
    arguments = {"keyword_name": keyword_name, "parameters": parameters}
    return await run_guarded(ctx, "validate_keyword_params", arguments,
                             lambda: validate(ctx.context.config, keyword_name, parameters))


@function_tool
async def check_pydyna_script(ctx: RunContextWrapper[ChampionContext], path: str | None = None,
                              code: str | None = None) -> str:
    """Check a PyDyna (ansys-dyna-core) script against the API of the installed package; nothing is run.
    Reports, with line numbers: unknown imports, keyword classes, methods and attributes; unknown,
    missing or too many arguments; positional arguments to keyword classes; read-only properties;
    names that are not fields of a keyword (PyDyna ignores them without an error); fields of an
    option card (such as TITLE) given to the constructor without switching the option on.
    Also (T1.2.5): shell elements with fewer than 3 distinct nodes (error); *CONTROL_ / *DATABASE_
    keywords and deck.title that the user's request does not name (warning: remove them).

    Args:
        path: A .py file; a relative path starts at the working folder. Give path or code.
        code: The script text, for a script that is not saved yet. Give path or code.
    """
    path, code = script_path(path), script_code(code)  # T1.2.3/T1.2.4: also for the guard
    arguments = {"path": path} if path is not None else {"code_chars": len(code or "")}
    return await run_guarded(ctx, "check_pydyna_script", arguments,
                             lambda: script_check(ctx.context, installed_catalog(), path, code, deck_rules=True))


def template_argument_error(ctx: Any, error: Exception) -> str:
    """T1.2.2: what the model gets for wrong pydyna_template arguments (the SDK's own text names nothing)."""
    names = ", ".join(item["name"] for item in tpl.listing())
    return (f"ERROR: pydyna_template takes one argument, name (lowercase): {names}, or \"\" for the list; "
            f"for example {{\"name\": \"deck_skeleton\"}}")


@function_tool(failure_error_function=template_argument_error)
async def pydyna_template(ctx: RunContextWrapper[ChampionContext], name: str) -> str:
    """Checked PyDyna (ansys-dyna-core) starter script, built only with the offline Deck and keywords
    API (no server, no DynaMech). name "" gives the list of templates; a template name gives the
    script text, which writes a .k deck next to itself when the user runs it. material_section_part
    for a material, section and part; deck_skeleton only when the user asks for a deck skeleton or
    a runnable analysis deck.

    Args:
        name: material_section_part (*MAT_024, *SECTION_SHELL, *PART) or deck_skeleton (control
            and output keywords, only on request); "" for the list.
    """
    # T1.2.2 (Linux, 28 Nov 2026): name is required, so {"Name": ...} is an argument error the
    # model sees, not a silent list without the template code.
    return await run_guarded(ctx, "pydyna_template", {"name": name}, lambda: template_result(name))


@function_tool
async def dpf_template(ctx: RunContextWrapper[ChampionContext], name: str) -> str:
    """Checked PyDPF starter script for LS-DYNA results (ansys-dpf-core binout readers). name "" gives the
    list; binout_global_energies gives a script that writes kinetic, internal and total energy over time
    to a CSV. The list also says what the installed DPF cannot read (section forces).

    Args:
        name: binout_global_energies, or "" for the list.
    """
    return await run_guarded(ctx, "dpf_template", {"name": name}, lambda: dpf_template_result(name))


@function_tool
async def lookup_dpf_api(ctx: RunContextWrapper[ChampionContext], name: str) -> str:
    """Get the exact record of a PyDPF name from the installed ansys-dpf-post and ansys-dpf-core, with
    version and source file: a DPF operator (input and output pins with types and documents, LS-DYNA or
    not, usage line), a class (import line, methods, properties), a method, property or function
    (parameters, required or not, defaults, return type, docstring). Unknown names come back with close names.

    Args:
        name: For example "part_internal_energy", "ops.result.global_kinetic_energy", "load_simulation", "Model", "DataSources.set_result_file_path" or "TransientMechanicalSimulation.displacement".
    """
    return await run_guarded(ctx, "lookup_dpf_api", {"name": name},
                             lambda: api_record(installed_dpf_catalog(), name))


@function_tool
async def find_dpf_operators(ctx: RunContextWrapper[ChampionContext], query: str, lsdyna: bool = False,
                             category: str | None = None, n_results: int = 10) -> str:
    """Find DPF operators of the installed ansys-dpf-core whose name or description has the words of
    the query (exact words, best first). Use lsdyna=true for LS-DYNA results (d3plot, binout: part
    and global energies, contact forces ...).

    Args:
        query: Words of the result, for example "internal energy part" or "contact force".
        lsdyna: Only operators for LS-DYNA results.
        category: Optional operator family: result, math, mesh, scoping, utility, ...
        n_results: Number of results (1-30, default 10).
    """
    arguments = {"query": query, "lsdyna": lsdyna, "category": category, "n_results": n_results}
    return await run_guarded(ctx, "find_dpf_operators", arguments,
                             lambda: dpf_operators(installed_dpf_catalog(), query, lsdyna, category, n_results))


@function_tool
async def check_dpf_script(ctx: RunContextWrapper[ChampionContext], path: str | None = None,
                           code: str | None = None) -> str:
    """Check a PyDPF (ansys-dpf-post / ansys-dpf-core) script against the API of the installed packages;
    nothing is run and no DPF server is needed. Reports, with line numbers: unknown imports, names,
    operators, methods and attributes; unknown, missing or too many arguments; unknown operator input
    and output pins (op.inputs.<pin>, op.outputs.<pin>); read-only properties.

    Args:
        path: A .py file; a relative path starts at the working folder. Give path or code.
        code: The script text, for a script that is not saved yet. Give path or code.
    """
    path, code = script_path(path), script_code(code)  # T1.2.3/T1.2.4: also for the guard
    arguments = {"path": path} if path is not None else {"code_chars": len(code or "")}
    return await run_guarded(ctx, "check_dpf_script", arguments,
                             lambda: script_check(ctx.context, installed_dpf_catalog(), path, code))


# ---------------------------------------------------------------- search tools (M1, T1.1)

def _search_tool(name: str, collection: str, description: str, category: bool = False):
    """An M1 search tool; before M1 runs it: old path keys must match the root, the category is checked."""
    tool = make_search_tool(name=name, agent="pydyna", collection=collection, description=description,
                            filters={"category": "category"} if category else None)
    search = tool.on_invoke_tool

    async def invoke(ctx, raw: str) -> str:
        try:
            args = json.loads(raw or "{}")
        except json.JSONDecodeError:
            return await search(ctx, raw)  # M1 reports bad arguments itself
        try:
            config = ctx.context.config
            check_search_paths(config)
            if category and isinstance(args, dict):
                args["category"] = keyword_category(config, args.get("category"))
                raw = json.dumps(args)
        except (KnowledgeError, ToolError) as exc:
            message = str(exc)

            def refuse():
                raise ToolError(message)

            return await run_guarded(ctx, name, args if isinstance(args, dict) else {}, refuse)  # audited
        return await search(ctx, raw)

    tool.on_invoke_tool = invoke
    return tool


search_keyword = _search_tool(
    "search_keyword", rec.KW_COLLECTION,
    "Search LS-DYNA keywords by meaning. Use category to search only one family, for example \"material\" "
    "for material model choice or \"contact\" for contact algorithm choice (others: section, control, output, "
    "element, load, boundary, part, node, definition, or another prefix in lower case such as airbag). "
    "Query: what the keyword is for, for example \"piecewise linear plasticity for steel\".", category=True)
search_pydyna_api = _search_tool(
    "search_pydyna_api", rec.API_COLLECTION,
    "Search the PyDyna (ansys-dyna-core) Python API docs, source code and examples. Results name the source "
    "file and chunk; confirm names with lookup_api. Query: what the code should do, for example "
    "\"create a deck with a shell part\".")
# ------------------------------------------------------------------ T1.3.4: search hits as a short list

DOCS = {"pydpf_post": (rec.DPF_POST_COLLECTION, "PyDPF-Post"), "pydpf_core": (rec.DPF_CORE_COLLECTION, "PyDPF-Core"),
        "pydyna_api": (rec.API_COLLECTION, "PyDyna")}
DOCS_HIT_LINE = 160
CHUNK_TITLE = re.compile(r"#chunk-\d+\s*$")  # the record title "<label> source.<path>#chunk-<n>" (source_data)
register(ToolRule("docs_hits", "none", "Search hits of one PyDyna knowledge collection as a short list; reads "
                                       "only Champion's knowledge root"))


WORD = re.compile(r"[A-Za-z]{3,}")


def _first_text_line(document: str) -> str:
    """The line shown under a hit. T1.3.4a (Linux 5 Dec 2026): skip the record title
    "<label> source.<path>#chunk-<n>" and the "Source: " line. T1.3.4b (Linux 7 Dec 2026: hits showed "+00",
    "######", "number" - the rest of a line cut by the chunk split): the first line with at least two words of
    three letters or more; if no line has that, the first non-empty line as before."""
    lines = [line.strip() for line in document.splitlines()
             if line.strip() and not CHUNK_TITLE.search(line) and not line.strip().startswith("Source: ")]
    return next((line for line in lines if len(WORD.findall(line)) >= 2), lines[0] if lines else "")


def docs_hits_text(config: Config, docs: str, query: str, n_results: int = 8) -> str:
    """T1.3.4 (Linux 4 Dec 2026: DPF-Post searched, then listed no hit and called Champion's template list
    "the PyDPF-Post documentation"): the hits of one search, best first, as Champion found them."""
    from champion.knowledge.search import search

    if docs not in DOCS:
        raise ToolError(f"docs must be one of {', '.join(DOCS)}")
    if not isinstance(query, str) or not query.strip():
        raise ToolError("the search text is empty")
    collection, label = DOCS[docs]
    check_search_paths(config)
    try:
        hits = search(config, "pydyna", collection, query.strip(), n_results)
    except KnowledgeError as exc:
        raise ToolError(str(exc)) from None
    lines = [f'{label} docs search for "{query.strip()}" (collection {collection}): {len(hits)} hit(s), best '
             "first. Champion ran the search on your words; no model chose, dropped or summarised the hits."]
    for number, hit in enumerate(hits, 1):
        first = _first_text_line(hit.document)
        if len(first) > DOCS_HIT_LINE:
            first = first[:DOCS_HIT_LINE] + "..."
        where = (hit.source or hit.id) + (f" chunk {hit.chunk}" if hit.chunk else "")
        score = f"{hit.score:.3f}" if hit.distance is not None else "-"
        lines.append(f"[{number}] score {score} | {where}\n    {first}")
    if not hits:
        lines.append("No hits.")
    lines.append("These are search hits, not checked facts: open the source (or ask about hit N) before relying on one.")
    return "\n".join(lines)


def _docs_hits_tool():
    from agents import FunctionTool

    schema = {"type": "object", "additionalProperties": False, "required": ["docs", "query"],
              "properties": {"docs": {"type": "string", "enum": list(DOCS),
                                      "description": "which docs: pydpf_post, pydpf_core or pydyna_api"},
                             "query": {"type": "string", "description": "what to search for, in words"}}}

    async def invoke(ctx, raw: str) -> str:
        try:
            args = json.loads(raw or "{}")
        except json.JSONDecodeError:
            return "ERROR: the arguments are not JSON"
        if not isinstance(args, dict):
            return "ERROR: the arguments must be an object"
        return await run_guarded(ctx, "docs_hits", args, lambda: docs_hits_text(
            ctx.context.config, str(args.get("docs") or ""), str(args.get("query") or "")))

    return FunctionTool(name="docs_hits", description=(
        "The search hits of the PyDPF-Post, PyDPF-Core or PyDyna docs as a short list (number, score, source "
        "file and chunk, first line), best first. Use it when the user asks to search the docs."),
        params_json_schema=schema, on_invoke_tool=invoke, strict_json_schema=True)


docs_hits = _docs_hits_tool()


search_pydpf_post = _search_tool(
    "search_pydpf_post", rec.DPF_POST_COLLECTION,
    "Search Ansys PyDPF-Post (post-processing of d3plot / binout results) source, docs and examples. Results "
    "name the source file and chunk; confirm names with lookup_dpf_api. Query: what to post-process, for "
    "example \"internal energy over time from d3plot\".")
search_pydpf_core = _search_tool(
    "search_pydpf_core", rec.DPF_CORE_COLLECTION,
    "Search Ansys PyDPF-Core (DPF operators, workflows, Model, DataSources, fields containers, d3plot / binout "
    "readers) source, docs and examples. Results name the source file and chunk; confirm pins with "
    "lookup_dpf_api. Query: what to do with DPF, for example \"read part energies from a binout with operators\".")

KEYWORD_TOOLS = (keyword_fields, lookup_keyword, search_keyword, validate_keyword_params, lookup_api)
# T1.4g (M3, 2 Dec 2026): a saved PyDyna deck script runs with M3 (static check, this extra check, reviewer,
# the user's approval every run, its own run folder in the working folder, where the deck is written).
PYDYNA_IMPORT = re.compile(r"^\s*(?:from\s+ansys\.dyna\.core\b|import\s+ansys\.dyna\.core\b)", re.MULTILINE)
DPF_IMPORT_TEXT = re.compile(r"^\s*(?:from\s+ansys\.dpf\b|import\s+ansys\.dpf\b)", re.MULTILINE)


def pydyna_run_findings(text: str) -> list[Finding]:
    """Extra check of run_pydyna_script: a PyDyna script, checked against the installed API."""
    if not PYDYNA_IMPORT.search(text):
        message = ("not a PyDyna script (it does not import ansys.dyna.core); run_pydyna_script runs only PyDyna "
                   "deck scripts")
        if DPF_IMPORT_TEXT.search(text):
            message += "; it imports ansys.dpf: a PyDPF script runs with run_dpf_script (ask: Run <name>.py)"
        return [Finding("error", 0, message)]
    result = api_check.check_source(installed_catalog(), text, "script")
    return [Finding("error" if issue["severity"] == api_check.ERROR else "warning", issue["line"],
                    f"check_pydyna_script {issue['code']}: {issue['message']}") for issue in result["issues"]]


MODEL_SCRIPT_MARK = "model_files.json"  # T1.5a-M0.3: every model-analysis script reads it


def pydyna_run_findings_cr24(text: str) -> list[Finding]:
    """CR-24.3 (AM5 round 1: the orchestrator sent "Run the PyDyna script model_extract_materials.py" to Code):
    a model-analysis script runs only with run_model_script on the Model sub-agent."""
    if MODEL_SCRIPT_MARK in text:
        return [Finding("error", 0, "this is a model-analysis script (it reads model_files.json): it runs only "
                                    "with run_model_script on the Model sub-agent. Do not analyse the model "
                                    "yourself; tell your leader that the Model sub-agent runs it")]
    return pydyna_run_findings(text)


run_pydyna_script = make_script_tool(
    "run_pydyna_script", lambda context: host_python(context, name="host Python (PyDyna)"),
    "Run a saved PyDyna (ansys-dyna-core) deck script: Champion checks it (Python rules and the installed "
    "PyDyna API), a reviewer checks it against the user's request, the user approves every run, and it runs "
    "in a new run folder in the working folder, where it writes the deck. The result has the exit code, the "
    "output and the files written with their first lines. Only when the user asks to run the script.",
    extra_checks=(pydyna_run_findings_cr24,), note="PyDyna deck script; the deck is written in the run folder",
    reviewer=default_reviewer)

# T1.2: the core write tools and both validators through guard.py (Code sub-agent only);
# T1.2.2: every write that changes a file runs both validators on it (guard rule 3)
CODE_CHECKS = (guard.validator_tool(check_pydyna_script), guard.validator_tool(code_check))
# T1.2.6 (Linux 30 Nov 2026: shell_part.py existed, Code had no read tool and invented the SHA-256 for
# file_write): filesystem_read gives the file text and its SHA-256
MODEL_FILE_SUFFIXES = (".k", ".key", ".dyn", ".inc")


def is_model_file(path) -> bool:
    return str(path).lower().endswith(MODEL_FILE_SUFFIXES)


def without_model_files(tool, who: str, hint: str):
    """CR-24.3 / CR-24.5: ``filesystem_read`` that refuses LS-DYNA model files (.k .key .dyn .inc) outside the
    script run folders (decks Champion's own runs wrote stay readable). The refusal is audited as a block."""
    import dataclasses
    import json as _json
    from pathlib import Path as _Path

    from champion.policy.scope import PolicyDenied
    from champion.tools.guard import run_guarded_async

    async def on_invoke_tool(ctx, raw: str):
        try:
            arguments = _json.loads(raw or "{}")
        except ValueError:
            arguments = {}
        path = str(arguments.get("path") or "")
        context = ctx.context
        if path and is_model_file(path):
            work = _Path(context.working_directory)
            target = _Path(os.path.realpath(work / os.path.expanduser(path)))
            runs = _Path(os.path.realpath(work / (context.config.get("execution.scripts.runs_folder")
                                                  or "champion_runs")))
            if runs not in target.parents:
                async def refuse():
                    raise PolicyDenied(f"{who} does not read engineering model files ({path}): {hint}")
                return await run_guarded_async(ctx, "filesystem_read", arguments, refuse)
        return await tool.on_invoke_tool(ctx, raw)

    return dataclasses.replace(tool, on_invoke_tool=on_invoke_tool)


def without_run_results(tool):
    """T1.5a-MC-W P6 (Delta 7 W1-W3: the Model sub-agent read result.json files in 12000-character chunks until the
    300000-token limit): a result.json of a check run folder is refused with the tool that summarises it."""
    import dataclasses
    import json as _json
    from pathlib import Path as _Path

    from champion.policy.scope import PolicyDenied
    from champion.tools.guard import run_guarded_async

    async def on_invoke_tool(ctx, raw: str):
        try:
            arguments = _json.loads(raw or "{}")
        except ValueError:
            arguments = {}
        path = str(arguments.get("path") or "") if isinstance(arguments, dict) else ""
        context = ctx.context
        if path and _Path(path).name == "result.json":
            work = _Path(context.working_directory)
            target = _Path(os.path.realpath(work / os.path.expanduser(path)))
            runs = _Path(os.path.realpath(work / (context.config.get("execution.scripts.runs_folder")
                                                  or "champion_runs")))
            if runs in target.parents:
                async def refuse():
                    raise PolicyDenied(f"result.json files are not read whole ({target.parent.name}): use "
                                       "check_result(run=<run number or run folder>) - findings and corrections in "
                                       "short form - or check_runs(model) for the earlier runs")
                return await run_guarded_async(ctx, "filesystem_read", arguments, refuse)
        return await tool.on_invoke_tool(ctx, raw)

    return dataclasses.replace(tool, on_invoke_tool=on_invoke_tool)


CODE_READ = without_model_files(filesystem_read, "the Code sub-agent",
                                "model analysis is the Model sub-agent's work (model questions and model_*.py runs "
                                "go there); tell your leader and stop")
CODE_TOOLS = (pydyna_template, lookup_api, search_pydyna_api, docs_hits, lookup_keyword, CODE_CHECKS[0], CODE_READ,
              *(guard.write_tool(tool, CODE_CHECKS) for tool in (file_create, file_edit, file_write)),
              CODE_CHECKS[1], run_pydyna_script)
# T1.3.2 (Linux 30 Nov 2026: "Write a PyDPF script energies.py ..." gave the code but no file): the DPF
# sub-agents write .py scripts with the same guard as Code; check_dpf_script and code_check run on every write
DPF_CHECKS = (guard.validator_tool(check_dpf_script), guard.validator_tool(code_check))
DPF_FILE_TOOLS = (DPF_CHECKS[0], filesystem_read,
                  *(guard.write_tool(tool, DPF_CHECKS) for tool in (file_create, file_edit, file_write)), DPF_CHECKS[1],
                  run_dpf_script)  # T1.4a: runs a checked script on the DPF server, with the user's approval
DPF_POST_TOOLS = (search_pydpf_post, docs_hits, dpf_template, lookup_dpf_api, find_dpf_operators, *DPF_FILE_TOOLS)
DPF_CORE_TOOLS = (search_pydpf_core, docs_hits, dpf_template, lookup_dpf_api, find_dpf_operators, *DPF_FILE_TOOLS)

# T1.5a-M0.4: the Model sub-agent - LS-DYNA model questions answered by a task-specific script run on the model
from champion.specialists.pydyna.model_files import make_model_files_tool, make_model_preview_tool  # noqa: E402
from champion.specialists.pydyna.model_run import run_model_script  # noqa: E402
from champion.specialists.pydyna.model_edit import make_model_edit_tool  # noqa: E402
from champion.specialists.pydyna.include_paths import make_localize_includes_tool  # noqa: E402
from champion.specialists.pydyna.library import make_library_tools  # noqa: E402
from champion.specialists.pydyna.test_models import make_test_deck_tool  # noqa: E402
from champion.skills import make_skill_tools  # noqa: E402

from champion.specialists.pydyna.check_links import make_check_runs_tool, with_recheck_of  # noqa: E402
from champion.specialists.pydyna.check_apply import make_tools as make_check_tools  # noqa: E402

model_files = make_model_files_tool()
model_preview = make_model_preview_tool()  # CR-24.5
MODEL_READ = without_model_files(filesystem_read, "the Model sub-agent",
                                 "use model_preview (a few lines and keyword counts); the whole model is read only "
                                 "by your script")
MODEL_CHECKS = (guard.validator_tool(code_check),)
MODEL_EDIT = make_model_edit_tool(file_edit)  # the one model-editing path (apply_check_correction reuses it)
MODEL_READ = without_run_results(MODEL_READ)  # T1.5a-MC-W P6: run results through check_result, not raw reads
MODEL_TOOLS = (model_files, model_preview, lookup_keyword, keyword_fields, search_keyword, lookup_api, search_pydyna_api,
               MODEL_READ, *(guard.write_tool(tool, MODEL_CHECKS) for tool in (file_create, file_edit, file_write)),
               MODEL_CHECKS[0], with_recheck_of(run_model_script), make_check_runs_tool(),
               file_hash, MODEL_EDIT, *make_check_tools(MODEL_EDIT), make_localize_includes_tool(MODEL_EDIT),  # F9/F10
                # T1.5a-MC-W P6: check_result, apply_check_correction
               *make_library_tools(),  # T1.5a-F: library_search (read), library_use (edit)
               make_test_deck_tool(),  # T1.5a-B: Champion's generated test decks for trial runs  # T1.5a-MC5: approved corrections of the user's model
               *make_skill_tools("pydyna_model"))  # S1.1: list_skills, load_skill (read only; Model only)
