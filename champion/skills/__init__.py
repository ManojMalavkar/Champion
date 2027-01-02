"""S1.1 (user approval 1 Jan 2027): engineering Skills - procedural instructions for one specialist.

A skill is a folder ``<root>/<id>/`` with exactly two files: ``skill.yaml`` (metadata) and ``instructions.md`` (the
procedure: when to use it, which existing tools to call, how to report, what not to claim). A skill is text only:
this module imports no code from it, registers no tool, grants no right, changes no access level and writes
nothing. Deterministic parsers, executors and safety gates stay Champion tools.

Every skill is validated before it is shown to an agent (each list_skills / load_skill call) and by
``champion skills check``: schema version, exact keys, no duplicate YAML keys, id = folder name, unique ids,
known specialists and tools, no library scripts (schema 1), instructions present and matching the SHA-256 recorded
in skill.yaml, no symlinks, no other files, no path outside the skills root.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml
from agents import RunContextWrapper

BUILTIN = Path(__file__).resolve().parent / "builtin"
SCHEMA_VERSIONS = (1,)
KEYS = ("schema_version", "id", "version", "description", "specialists", "tools", "library_scripts", "owner",
        "status", "instructions_sha256")
STATUSES = ("pilot", "active")
SPECIALISTS = ("pydyna_model",)  # S1: PyDyna/Model only; ANSA/META or HPC later add their names here
SKILL_TOOLS = ("list_skills", "load_skill")
ID = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
VERSION = re.compile(r"^\d+\.\d+(?:\.\d+)?$")
SHA = re.compile(r"^[0-9a-f]{64}$")
FILES = ("instructions.md", "skill.yaml")
MAX_YAML, MAX_TEXT = 8 * 1024, 16 * 1024


@dataclass(frozen=True)
class Skill:
    id: str
    version: str
    description: str
    specialists: tuple[str, ...]
    tools: tuple[str, ...]
    owner: str
    status: str
    instructions: str
    sha256: str


class _UniqueKeys(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    keys = [loader.construct_object(key, deep=deep) for key, _ in node.value]
    repeated = sorted({str(k) for k in keys if keys.count(k) > 1})
    if repeated:
        raise yaml.constructor.ConstructorError(None, None, f"duplicate key(s) {', '.join(repeated)}", node.start_mark)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_UniqueKeys.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def _strings(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def _read(file: Path, limit: int) -> str:
    if file.is_symlink() or not file.is_file():
        raise ValueError(f"{file.name} is missing, not a regular file, or a symlink")
    data = file.read_bytes()
    if len(data) > limit:
        raise ValueError(f"{file.name} is {len(data)} bytes (limit {limit})")
    if b"\x00" in data:
        raise ValueError(f"{file.name} contains NUL bytes")
    return data.decode("utf-8")  # strict: not UTF-8 is an error


def validate_folder(folder: Path, root: Path, tools_of: Callable[[str], set[str]]) -> Skill:
    """One skill folder -> Skill, or ValueError naming the first problem."""
    if folder.is_symlink():
        raise ValueError("the skill folder is a symlink")
    real_root = root.resolve()
    if folder.resolve().parent != real_root:
        raise ValueError("the skill folder is outside the skills root")
    if not ID.match(folder.name):
        raise ValueError(f"folder name {folder.name!r} is not a skill id (lowercase words joined by dots)")
    entries = sorted(entry.name for entry in folder.iterdir())
    links = [name for name in entries if (folder / name).is_symlink()]
    if links:
        raise ValueError(f"symlink(s) in the skill folder: {', '.join(links)}")
    extra = [name for name in entries if name not in FILES]
    if extra:
        raise ValueError(f"unexpected file(s) (a skill has only {' and '.join(FILES[::-1])}): {', '.join(extra)}")
    try:
        meta = yaml.load(_read(folder / "skill.yaml", MAX_YAML), Loader=_UniqueKeys)
    except yaml.YAMLError as exc:
        raise ValueError(f"skill.yaml is not valid YAML: {' '.join(str(exc).split())[:200]}") from None
    if not isinstance(meta, dict):
        raise ValueError("skill.yaml is not a mapping")
    missing = [key for key in KEYS if key not in meta]
    unknown = sorted(str(key) for key in meta if key not in KEYS)
    if missing or unknown:
        raise ValueError("skill.yaml keys: " + "; ".join(filter(None, [
            missing and f"missing {', '.join(missing)}", unknown and f"unknown {', '.join(unknown)}"])))
    if meta["schema_version"] not in SCHEMA_VERSIONS or isinstance(meta["schema_version"], bool):
        raise ValueError(f"unsupported schema_version {meta['schema_version']!r} (supported: "
                         f"{', '.join(map(str, SCHEMA_VERSIONS))})")
    if meta["id"] != folder.name:
        raise ValueError(f"id {meta['id']!r} differs from the folder name {folder.name!r}")
    for key in ("version", "description", "owner", "status", "instructions_sha256"):
        if not isinstance(meta[key], str) or not meta[key].strip():
            raise ValueError(f"{key} must be a non-empty string")
    if not VERSION.match(meta["version"]):
        raise ValueError(f"version {meta['version']!r} is not N.N or N.N.N")
    if meta["status"] not in STATUSES:
        raise ValueError(f"status {meta['status']!r} is not one of {', '.join(STATUSES)}")
    if not SHA.match(meta["instructions_sha256"]):
        raise ValueError("instructions_sha256 must be 64 lowercase hex digits")
    for key in ("specialists", "tools"):
        if not _strings(meta[key]) or not meta[key] or len(set(meta[key])) != len(meta[key]):
            raise ValueError(f"{key} must be a non-empty list of distinct names")
    if meta["library_scripts"] != []:
        raise ValueError("library_scripts must be [] in schema_version 1 (library scripts are not supported yet)")
    unknown = [name for name in meta["specialists"] if name not in SPECIALISTS]
    if unknown:
        raise ValueError(f"unknown specialist(s) {', '.join(unknown)} (supported: {', '.join(SPECIALISTS)})")
    for specialist in meta["specialists"]:
        available = tools_of(specialist) - set(SKILL_TOOLS)
        absent = [name for name in meta["tools"] if name not in available]
        if absent:
            raise ValueError(f"tool(s) {', '.join(absent)} do not exist on specialist {specialist}")
    text = _read(folder / "instructions.md", MAX_TEXT)
    if not text.strip():
        raise ValueError("instructions.md is empty")
    digest = hashlib.sha256((folder / "instructions.md").read_bytes()).hexdigest()
    if digest != meta["instructions_sha256"]:
        raise ValueError(f"instructions.md SHA-256 {digest[:12]}... differs from instructions_sha256 "
                         f"{meta['instructions_sha256'][:12]}... (changed or corrupted)")
    return Skill(meta["id"], meta["version"], " ".join(meta["description"].split()), tuple(meta["specialists"]),
                 tuple(meta["tools"]), meta["owner"], meta["status"], text, digest)


def model_tools(specialist: str) -> set[str]:
    """The tool names of a specialist (lazy import: the tool modules import this module)."""
    if specialist == "pydyna_model":
        from champion.specialists.pydyna.tools import MODEL_TOOLS

        return {tool.name for tool in MODEL_TOOLS}
    return set()


def load_all(root: Path = BUILTIN, tools_of: Callable[[str], set[str]] = model_tools
             ) -> tuple[dict[str, Skill], list[str]]:
    """Every valid skill by id, and one problem line per rejected folder (nothing rejected is ever exposed)."""
    skills: dict[str, Skill] = {}
    problems: list[str] = []
    if root.is_symlink():
        return {}, [f"{root}: the skills root is a symlink"]
    if not root.is_dir():
        return {}, []
    folders = sorted(entry for entry in root.iterdir() if not entry.name.startswith("."))
    lower: dict[str, list[str]] = {}
    for folder in folders:
        lower.setdefault(folder.name.lower(), []).append(folder.name)
    for folder in folders:
        if not folder.is_dir() or folder.is_symlink():
            problems.append(f"{folder.name}: not a skill folder (a file or a symlink)")
            continue
        twins = lower[folder.name.lower()]
        if len(twins) > 1:
            problems.append(f"{folder.name}: duplicate skill id ({', '.join(twins)})")
            continue
        try:
            skill = validate_folder(folder, root, tools_of)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            problems.append(f"{folder.name}: {exc}")
            continue
        skills[skill.id] = skill
    return skills, problems


def list_text(specialist: str, root: Path = BUILTIN, tools_of=model_tools) -> str:
    skills, problems = load_all(root, tools_of)
    mine = [skill for skill in skills.values() if specialist in skill.specialists]
    lines = [f"{skill.id} {skill.version} ({skill.status}): {skill.description}" for skill in mine]
    head = (f"{len(mine)} skill(s) for {specialist}. Skills are procedures (text only): load_skill(id) gives the "
            "steps; they add no tool and no right.")
    tail = [f"{len(problems)} skill folder(s) failed validation and are not available (champion skills check)."] \
        if problems else []
    return "\n".join([head, *lines, *tail]) if mine or tail else f"No skills for {specialist}."


def load_text(specialist: str, skill_id: str, root: Path = BUILTIN, tools_of=model_tools) -> str:
    if not isinstance(skill_id, str) or not ID.match(skill_id):
        return f"Not run: {skill_id!r} is not a skill id (lowercase words joined by dots, no paths)"
    skills, problems = load_all(root, tools_of)
    skill = skills.get(skill_id)
    if skill is None or specialist not in skill.specialists:
        failed = [line for line in problems if line.startswith(f"{skill_id}:")]
        why = f" ({failed[0][len(skill_id) + 2:][:300]})" if failed else ""
        return f"Not run: no valid skill {skill_id} for {specialist}{why}. list_skills shows the available ones"
    return (f"Skill {skill.id} {skill.version} ({skill.status}), instructions SHA-256 {skill.sha256}. Tools it uses "
            f"(already yours; the skill adds none): {', '.join(skill.tools)}.\n\n{skill.instructions.strip()}")


def check_text(root: Path = BUILTIN, tools_of=model_tools) -> tuple[int, str]:
    skills, problems = load_all(root, tools_of)
    lines = [f"OK   {s.id} {s.version} ({s.status}) specialists={','.join(s.specialists)} tools={','.join(s.tools)} "
             f"sha256={s.sha256[:16]}..." for s in skills.values()]
    lines += [f"FAIL {line}" for line in problems]
    summary = f"{len(skills)} valid, {len(problems)} rejected skill folder(s) in {root}"
    return (1 if problems else 0), "\n".join([*lines, summary])


def make_skill_tools(specialist: str, root: Path | None = None) -> tuple:
    """The two read-only tools for ``specialist`` (audited through run_guarded)."""
    from agents import function_tool

    from champion.policy.tool_policy import ToolRule, has_rule, register
    from champion.tools.guard import requires, run_guarded

    for name, text in (("list_skills", "List the procedure skills of this specialist (read only)"),
                       ("load_skill", "Read one procedure skill's validated instructions (read only)")):
        if not has_rule(name):
            register(ToolRule(name, "read", text))

    async def list_skills(ctx: RunContextWrapper) -> str:
        """List the procedure skills you can load (id, version, status, when to use it). A skill is text only: it
        gives steps that use your existing tools and adds no tool and no right."""
        return await run_guarded(ctx, "list_skills", {"specialist": specialist},
                                 lambda: list_text(specialist, root or BUILTIN))

    async def load_skill(ctx: RunContextWrapper, skill_id: str) -> str:
        """Load one skill's validated instructions; follow them for that task.

        Args:
            skill_id: The skill id from list_skills (for example lsdyna.localize_includes).
        """
        return await run_guarded(ctx, "load_skill", {"skill_id": skill_id, "specialist": specialist},
                                 lambda: load_text(specialist, skill_id, root or BUILTIN))

    return (function_tool(list_skills, is_enabled=requires("read")),
            function_tool(load_skill, is_enabled=requires("read")))
