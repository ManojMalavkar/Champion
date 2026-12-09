"""``champion doctor``: check that Champion is ready to run.

Each check returns a ``CheckResult`` with status OK, WARN or FAIL. Checks never
raise and never print the OpenAI key. ``champion doctor`` exits with code 1 when
any check fails, so it can also be used in scripts.
"""

from __future__ import annotations

import importlib.util
import os
import stat
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Callable, Mapping

from champion.core.config import GENAI_PROVIDERS, PLACEHOLDER_MODEL, Config, agent_model_ids, get_openai_api_key, model_api

OK, WARN, FAIL = "OK", "WARN", "FAIL"
API_NAMES = {"chat": "Chat Completions API", "responses": "Responses API"}  # CR-7: llm.api

# (import name, distribution name, needed for)
REQUIRED_PACKAGES = [
    ("agents", "openai-agents", "agents"),
    ("openai", "openai", "OpenAI client"),
    ("yaml", "PyYAML", "config"),
    ("dotenv", "python-dotenv", ".env key file"),
    ("rich", "rich", "terminal output"),
    ("textual", "textual", "terminal UI (step 5)"),
]
OPTIONAL_PACKAGES = [
    ("numpy", "numpy", "knowledge store and search (M1, extra 'knowledge')"),
    ("sentence_transformers", "sentence-transformers", "embeddings (M1, extra 'knowledge')"),
]


@dataclass
class CheckResult:
    name: str
    status: str
    detail: str


def _version(dist: str) -> str:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "?"


def check_python() -> CheckResult:
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < (3, 10):
        return CheckResult("Python", FAIL, f"{version}; Champion needs Python 3.10 or newer")
    return CheckResult("Python", OK, f"{version} ({sys.executable})")


def check_config(config: Config) -> list[CheckResult]:
    results = []
    if config.path is None:
        results.append(CheckResult("Config file", WARN,
                                   "none found, using defaults (copy config/config.example.yaml to config/config.yaml)"))
    else:
        results.append(CheckResult("Config file", OK, str(config.path)))
    for warning in config.warnings:
        results.append(CheckResult("Config key", WARN, warning))
    model = config.get("llm.model_id")
    if model == PLACEHOLDER_MODEL:
        results.append(CheckResult("Model", FAIL, "set llm.model_id in config.yaml"))
    else:
        fallback = config.get("llm.model_ids") or []
        extra = f", fallback: {', '.join(fallback)}" if fallback else ""
        results.append(CheckResult("Model", OK, f"{model}{extra}"))
    own = agent_model_ids(config)  # CR-8
    if own:
        results.append(CheckResult("Agent models", OK, ", ".join(f"{name} {model}" for name, model in own.items())
                                   + f"; all other agents: {model}"))
    api = model_api(config)  # CR-7
    results.append(CheckResult("Model API", OK, f"{API_NAMES[api]} (llm.api: {config.get('llm.api')})"))
    if is_genai(config):  # CR-17
        from champion.core.genai import bedrock_url, guardian_url, token_url

        url = bedrock_url(config) if config.get("llm.provider") == "bedrock" else guardian_url(config)
        results.append(CheckResult("GenAI platform", OK, f"{config.get('llm.provider')} "
                                   f"{config.get('genai.environment')}: {url} (token: {token_url(config)})"))
    level = config.get("policy.default_level")
    results.append(CheckResult("Default access level", OK, level))
    tracing = config.get("llm.tracing")
    results.append(CheckResult("SDK tracing", WARN if tracing else OK,
                               "on: traces are sent to OpenAI" if tracing else "off"))
    if not config.get("llm.verify_tls"):
        results.append(CheckResult("TLS certificate check", WARN,
                                   f"off (llm.verify_tls: false) for {config.get('llm.base_url')}: "
                                   "the server is not verified (like curl -k)"))
    return results


def check_api_key(config: Config, env: Mapping[str, str] | None = None) -> list[CheckResult]:
    if is_genai(config):  # CR-17
        return check_genai(config, env)
    api_key_env = config.get("llm.api_key_env")
    key, source = get_openai_api_key(config.root, env, api_key_env)
    if key is None:
        return [CheckResult("OpenAI key", FAIL,
                            f"{api_key_env} not found in the environment or {config.root / '.env'}")]
    results = [CheckResult("OpenAI key", OK, f"found in {source} (value not shown)")]
    dotenv_file = config.root / ".env"
    if source == ".env" and os.name == "posix":
        mode = stat.S_IMODE(dotenv_file.stat().st_mode)
        if mode & 0o077:
            results.append(CheckResult(".env permissions", WARN,
                                       f"{oct(mode)}: readable by others; run chmod 600 {dotenv_file}"))
    return results


def check_packages(find_spec: Callable = importlib.util.find_spec) -> list[CheckResult]:
    results = []
    for module, dist, purpose in REQUIRED_PACKAGES:
        if find_spec(module) is None:
            results.append(CheckResult(f"Package {dist}", FAIL, f"missing (needed for {purpose}); pip install -e ."))
        else:
            results.append(CheckResult(f"Package {dist}", OK, _version(dist)))
    for module, dist, purpose in OPTIONAL_PACKAGES:
        if find_spec(module) is None:
            results.append(CheckResult(f"Package {dist}", WARN, f"not installed (optional: {purpose})"))
        else:
            results.append(CheckResult(f"Package {dist}", OK, _version(dist)))
    return results


def _nearest_existing(path: Path) -> Path:
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def check_paths(config: Config) -> list[CheckResult]:
    results = []
    work = Path(config.get("execution.working_directory"))
    if work.is_dir():
        results.append(CheckResult("Working directory", OK, str(work)))
    else:
        results.append(CheckResult("Working directory", FAIL, f"not a folder: {work}"))

    for key, label in (("storage.audit_db", "Audit database"), ("storage.log_dir", "Log folder")):
        target = Path(config.get(key))
        parent = _nearest_existing(target if key == "storage.log_dir" else target.parent)
        if key == "storage.audit_db" and target.is_file() and _audit_locked(target):  # CR-18
            results.append(CheckResult(label, WARN, f"{target}: locked by another process now (another "
                                                    "Champion session?); Champion waits for it"))
        elif os.access(parent, os.W_OK):
            results.append(CheckResult(label, OK, f"{target} (writable)"))
        else:
            results.append(CheckResult(label, FAIL, f"{target}: cannot write in {parent}"))

    results.append(check_memory(config))
    return results


def _audit_locked(path: Path) -> bool:
    """CR-18: True when another connection holds a write lock on the audit database right now."""
    import sqlite3

    try:
        db = sqlite3.connect(str(path), timeout=0.2)
        try:
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
        finally:
            db.close()
    except sqlite3.OperationalError as exc:
        return "locked" in str(exc).lower() or "busy" in str(exc).lower()
    return False


def check_knowledge(config: Config) -> list[CheckResult]:
    """M1: the knowledge bases the agents declare (same checks as ``champion kb status``)."""
    from champion.knowledge.status import knowledge_status

    return [CheckResult(line.name, line.status, line.detail) for line in knowledge_status(config)]


def check_programs(config: Config) -> list[CheckResult]:
    """M2: one line per declared program (same as ``champion programs list``); never FAIL."""
    from champion.programs.manifest import TRUSTED, program_states
    from champion.programs.tools import refused_programs
    from champion.specialists.registry import load_builtin_specialists, registered_specialists

    load_builtin_specialists()
    states = program_states(config, Path(config.get("execution.working_directory")))
    if not states:
        return [CheckResult("Programs", OK, f"none declared ({config.get('programs.folder')})")]
    refused = refused_programs(states, registered_specialists())  # CR-5
    return [CheckResult(f"Program {s.name}", WARN, f"not offered: {refused[s.name]}") if s.name in refused
            else CheckResult(f"Program {s.name}", OK if s.status == TRUSTED else WARN, f"{s.status}: {s.detail}")
            for s in states]


def check_memory(config: Config) -> CheckResult:
    """M6: one line; with memory on, the user memory folder must be writable."""
    if not config.get("memory.enabled"):
        return CheckResult("Memory", OK, "off (memory.enabled: false)")
    root = Path(config.get("memory.user_root"))
    parent = _nearest_existing(root)
    layers = [name for name, key in (("runtime state", "runtime_state"), ("summaries", "summaries"),
                                     ("preferences", "preferences")) if config.get(f"memory.{key}")]
    if not os.access(parent, os.W_OK):
        return CheckResult("Memory", FAIL, f"{root}: cannot write in {parent}")
    return CheckResult("Memory", OK, f"on: {', '.join(layers) or 'working memory only'}; {root}")


def models_to_check(config: Config) -> list[str]:
    """llm.model_id, the fallback list and (CR-8) every agent's own model, each once."""
    return list(dict.fromkeys([
        config.get("llm.model_id"),
        *(config.get("llm.model_ids") or []),
        *agent_model_ids(config).values(),
    ]))


PING_TOOL = {"name": "ping", "description": "Connection test: call it with text 'ok'.",
             "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                            "required": ["text"]}}
PING_PROMPT = "Call the tool ping with text 'ok'. Do not answer in text."


def check_tool_calls(config: Config, env: Mapping[str, str] | None = None) -> list[CheckResult]:
    """CR-8: can each model call a tool through the API the chat uses? One small request per model
    with one test tool (the tool is never run). WARN: answered without a tool call, or (Responses
    API) the call came back as an ``mcp_call`` item (CR-7: use llm.api: chat)."""
    if is_genai(config):  # CR-17
        return check_genai_online(config, env, tools=True)
    key, _ = get_openai_api_key(config.root, env, config.get("llm.api_key_env"))
    if key is None:
        return [CheckResult("Tool calls", FAIL, "skipped: no key")]
    chat = model_api(config) == "chat"
    try:
        from openai import OpenAI

        http_client = None
        if not config.get("llm.verify_tls"):  # like curl -k; only with an internal llm.base_url
            from openai import DefaultHttpxClient

            http_client = DefaultHttpxClient(verify=False)
        client = OpenAI(api_key=key, base_url=config.get("llm.base_url"), timeout=30, max_retries=0,
                        http_client=http_client)
    except Exception as exc:  # report the error type only; messages may echo request details
        return [CheckResult("Tool calls", FAIL, type(exc).__name__)]
    results = []
    for model in models_to_check(config):
        name = f"Model {model} tools"
        try:
            if chat:
                response = client.chat.completions.create(
                    model=model, max_tokens=256, messages=[{"role": "user", "content": PING_PROMPT}],
                    tools=[{"type": "function", "function": PING_TOOL}])
                kinds = ["function_call" for _ in (response.choices[0].message.tool_calls or [])]
            else:
                response = client.responses.create(
                    model=model, max_output_tokens=256, tools=[{"type": "function", **PING_TOOL}],
                    input=[{"role": "user", "content": [{"type": "input_text", "text": PING_PROMPT}]}])
                kinds = [getattr(item, "type", "") for item in (response.output or [])]
        except Exception as exc:  # report the error type only; messages may echo request details
            status = getattr(exc, "status_code", None)
            results.append(CheckResult(name, FAIL, f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")))
            continue
        if "function_call" in kinds:
            results.append(CheckResult(name, OK, f"tool call returned ({API_NAMES['chat' if chat else 'responses']})"))
        elif "mcp_call" in kinds:
            results.append(CheckResult(name, WARN, "the tool call came back as an mcp_call item, which Champion "
                                                   "cannot use: set llm.api: chat (CR-7)"))
        else:
            results.append(CheckResult(name, WARN, "answered without calling the tool"))
    return results


def check_online(config: Config, env: Mapping[str, str] | None = None) -> list[CheckResult]:
    """Check the primary model and configured alternatives with one small request each.

    ``openai``: Responses API. ``databricks``: Chat Completions API on the
    workspace Unity AI Gateway (``llm.base_url``).
    """
    if is_genai(config):  # CR-17
        return check_genai_online(config, env)
    key, _ = get_openai_api_key(config.root, env, config.get("llm.api_key_env"))
    if key is None:
        return [CheckResult("OpenAI connection", FAIL, "skipped: no key")]

    models = models_to_check(config)
    try:
        from openai import OpenAI

        http_client = None
        if not config.get("llm.verify_tls"):  # like curl -k; only with an internal llm.base_url
            from openai import DefaultHttpxClient

            http_client = DefaultHttpxClient(verify=False)
        client = OpenAI(api_key=key, base_url=config.get("llm.base_url"), timeout=15, max_retries=0,
                        http_client=http_client)
    except Exception as exc:  # report the error type only; messages may echo request details
        status = getattr(exc, "status_code", None)
        code = f" (HTTP {status})" if status else ""
        return [CheckResult("OpenAI connection", FAIL, f"{type(exc).__name__}{code}")]

    chat = model_api(config) == "chat"  # CR-7: the API the chat uses
    results = []
    for model in models:
        try:
            if chat:
                client.chat.completions.create(
                    model=model,
                    max_tokens=16,
                    messages=[{"role": "user", "content": "Reply with OK."}],
                )
            else:
                client.responses.create(
                    model=model,
                    max_output_tokens=16,
                    input=[{"role": "user", "content": [{"type": "input_text", "text": "Reply with OK."}]}],
                )
            api = API_NAMES["chat" if chat else "responses"]
            if config.get("llm.provider") == "databricks":
                api += " (AI Gateway)"
            results.append(CheckResult(f"Model {model}", OK, f"{api} succeeded"))
        except Exception as exc:  # report the error type only; messages may echo request details
            status = getattr(exc, "status_code", None)
            code = f" (HTTP {status})" if status else ""
            results.append(CheckResult(f"Model {model}", FAIL, f"{type(exc).__name__}{code}"))
    return results


# ----------------------------------------------- CR-17: Stellantis GenAI platform (Bedrock, Guardian)

def is_genai(config: Config) -> bool:
    return config.get("llm.provider") in GENAI_PROVIDERS


def check_genai(config: Config, env: Mapping[str, str] | None = None) -> list[CheckResult]:
    """Secrets found (values never shown), certificate and key files, boto3 for Bedrock."""
    from pathlib import Path

    from champion.core.genai import find_secrets

    results = []
    sources = find_secrets(config, env)
    for name, source in sources.items():
        if source == "missing":
            results.append(CheckResult(f"GenAI secret {name}", FAIL,
                                       f"not found in the environment or {config.root / '.env'}"))
        else:
            results.append(CheckResult(f"GenAI secret {name}", OK, f"found in {source} (value not shown)"))
    for label in ("genai.cert_file", "genai.key_file"):
        path = config.get(label)
        if not path:
            results.append(CheckResult(label, FAIL, "not set in config.yaml"))
        elif not Path(path).is_file():
            results.append(CheckResult(label, FAIL, f"file not found: {path}"))
        else:
            mode = stat.S_IMODE(Path(path).stat().st_mode)
            if label == "genai.key_file" and os.name == "posix" and mode & 0o077:
                results.append(CheckResult(label, WARN, f"{path}: {oct(mode)}, readable by others; run chmod 600 {path}"))
            else:
                results.append(CheckResult(label, OK, path))
    if config.get("llm.provider") == "bedrock" and importlib.util.find_spec("boto3") is None:
        results.append(CheckResult("Package boto3", FAIL, "missing (needed for llm.provider bedrock); "
                                                          "pip install -e '.[bedrock]'"))
    dotenv_file = config.root / ".env"
    if ".env" in sources.values() and os.name == "posix":
        mode = stat.S_IMODE(dotenv_file.stat().st_mode)
        if mode & 0o077:
            results.append(CheckResult(".env permissions", WARN,
                                       f"{oct(mode)}: readable by others; run chmod 600 {dotenv_file}"))
    return results


def _genai_client(config: Config, env: Mapping[str, str] | None):
    """The client the chat uses, with short time limits and no retries."""
    if config.get("llm.provider") == "bedrock":
        from champion.core.bedrock import build_bedrock_client

        return build_bedrock_client(config, env, read_timeout=30, max_attempts=1)
    from champion.core.genai import build_guardian_client

    return build_guardian_client(config, env, timeout=30, max_retries=0)


def _genai_error(exc: BaseException) -> str:
    """The error type and HTTP status only (messages may echo request details); setup errors in full
    (they never hold a secret)."""
    from champion.core.genai import GenAISetupError

    if isinstance(exc, GenAISetupError):
        return str(exc)
    status = getattr(exc, "status_code", None)
    response = getattr(exc, "response", None)
    if status is None and isinstance(response, Mapping):  # botocore ClientError
        status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")


def check_genai_online(config: Config, env: Mapping[str, str] | None = None, *,
                       tools: bool = False) -> list[CheckResult]:
    """One small Chat Completions request per model through the Bedrock / Guardian client of the chat."""
    label = "Tool calls" if tools else "GenAI connection"
    try:
        client = _genai_client(config, env)
    except Exception as exc:  # noqa: BLE001
        return [CheckResult(label, FAIL, _genai_error(exc))]
    platform = f"{config.get('llm.provider')} {config.get('genai.environment')}"

    async def run() -> list[CheckResult]:
        results = []
        for model in models_to_check(config):
            try:
                if tools:
                    response = await client.chat.completions.create(
                        model=model, max_tokens=256, messages=[{"role": "user", "content": PING_PROMPT}],
                        tools=[{"type": "function", "function": PING_TOOL}])
                    if response.choices[0].message.tool_calls:
                        results.append(CheckResult(f"Model {model} tools", OK,
                                                   f"tool call returned ({API_NAMES['chat']}, {platform})"))
                    else:
                        results.append(CheckResult(f"Model {model} tools", WARN, "answered without calling the tool"))
                else:
                    await client.chat.completions.create(
                        model=model, max_tokens=16, messages=[{"role": "user", "content": "Reply with OK."}])
                    results.append(CheckResult(f"Model {model}", OK, f"{API_NAMES['chat']} succeeded ({platform})"))
            except Exception as exc:  # noqa: BLE001
                results.append(CheckResult(f"Model {model} tools" if tools else f"Model {model}", FAIL,
                                           _genai_error(exc)))
        close = getattr(client, "close", None)
        if callable(close):
            closing = close()
            if hasattr(closing, "__await__"):
                await closing
        return results

    import asyncio

    return asyncio.run(run())


def check_script_runs(config: Config) -> list[CheckResult]:
    """CR-23.3: one script-execution line - autonomy on or off, the OS sandbox, and that DPF runs ask."""
    if config.get("execution.scripts.autonomous") is not True:
        return [CheckResult("Script runs", OK, "every run asks for approval (execution.scripts.autonomous: false)")]
    if config.get("execution.scripts.sandbox") != "bwrap":
        return [CheckResult("Script runs", WARN, "autonomous is on, but execution.scripts.sandbox is not bwrap: "
                                                  "every run asks (no run without the OS sandbox)")]
    from champion.execution import sandbox

    problem = sandbox.probe(sandbox.program(config))
    if problem:
        return [CheckResult("Script runs", WARN, f"autonomous is on, but the OS sandbox is not usable ({problem}): "
                                                  "every run asks")]
    tools = ", ".join(config.get("execution.scripts.autonomous_tools") or []) or "none"
    return [CheckResult("Script runs", OK, f"autonomous inside the OS sandbox for: {tools}; DPF runs always ask")]


def run_checks(config: Config, *, online: bool = False,
               env: Mapping[str, str] | None = None) -> list[CheckResult]:
    results = [check_python()]
    for check in (lambda: check_config(config), lambda: check_api_key(config, env),
                  check_packages, lambda: check_paths(config), lambda: check_knowledge(config),
                  lambda: check_programs(config), lambda: check_script_runs(config)):
        try:
            results.extend(check())
        except Exception as exc:  # a broken check must not hide the others
            results.append(CheckResult("Doctor", FAIL, f"check crashed: {type(exc).__name__}: {exc}"))
    if online:
        results.extend(check_online(config, env))
        results.extend(check_tool_calls(config, env))  # CR-8
    return results


def render(results: list[CheckResult]) -> None:
    from rich.console import Console
    from rich.markup import escape
    from rich.table import Table

    colours = {OK: "green", WARN: "yellow", FAIL: "red"}
    table = Table(title="Champion doctor")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail", overflow="fold")
    for result in results:
        table.add_row(escape(result.name), f"[{colours[result.status]}]{result.status}[/]", escape(result.detail))
    console = Console()
    console.print(table)
    fails = sum(r.status == FAIL for r in results)
    warns = sum(r.status == WARN for r in results)
    console.print(f"{fails} failed, {warns} warnings")
