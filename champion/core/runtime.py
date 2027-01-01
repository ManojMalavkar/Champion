"""Runtime: connects config, OpenAI client, agent, session and Runner.

One ``ChampionRuntime`` lives for one chat. Each ``ask()`` is one
``Runner.run``: the SDK loop of model call -> tool calls -> model call ... until
the agent answers with text or ``orchestration.max_steps`` turns are used.

Design points:
* One ``AsyncOpenAI`` client, created here with the key from
  ``get_openai_api_key``; the key is not put in ``os.environ`` or a global.
  ``llm.base_url`` can point the same client at a gateway. With
  ``llm.provider: databricks`` it is the workspace Unity AI Gateway
  (``/ai-gateway/mlflow/v1``), which speaks the Chat Completions API, so the
  model is ``OpenAIChatCompletionsModel``; with ``openai`` it is
  ``OpenAIResponsesModel``.
* CR-17: ``llm.provider: bedrock`` gives a ``BedrockChatClient`` (``core/bedrock.py``, Converse API
  behind the same Chat Completions model), ``guardian`` an ``AsyncAzureOpenAI``; both with the
  PingFederate token and the mTLS certificate of ``core/genai.py``.
* Tracing is off unless ``llm.tracing`` is true (SDK traces go to OpenAI).
* ``llm.verify_tls: false`` (only with an internal ``llm.base_url``) turns
  the server certificate check off, like ``curl -k``; the chat start line and
  ``champion doctor`` say so.
* Conversation memory is an in-memory ``SQLiteSession``; only the last
  ``orchestration.history_turns`` turns are sent with each request, which keeps
  cost and context size bounded. ``new_session()`` forgets everything.
* The access level (``level`` argument, else ``policy.default_level``) and
  the audit log (``storage.audit_db``) live in the run context (step 2).
* M6 (CR-2), only with ``memory.enabled``: the history is chosen by the
  memory library (``memory.max_turns`` turns within ``memory.max_tokens``,
  older tool outputs cut); each ``ask()`` is one runtime-state request (L0)
  ended as done, failed or cancelled; turns dropped from the history are
  summarised right after the turn with the same model (L2). A failing
  summary never fails the turn. ``new_session()`` also clears the working
  memory.
"""

from __future__ import annotations

import asyncio
import functools
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from agents import (Agent, ModelSettings, OpenAIChatCompletionsModel, OpenAIResponsesModel, RunConfig, Runner,
                    SQLiteSession)
from agents.models.interface import Model
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

from champion.core.config import (GENAI_PROVIDERS, PLACEHOLDER_MODEL, Config, agent_model_id, agent_model_ids, get_openai_api_key,
                                  model_api)
from champion.core.context import ChampionContext
from champion.core.requests import begin_turn, routing_request, enforce_result_notices
from champion.core.hooks import ToolEvent, ToolEventRecorder
from champion.storage.audit import AuditLog


class RuntimeSetupError(RuntimeError):
    """Champion cannot start (no key, no model). The message says what to fix."""


def build_client(config: Config, env: Mapping[str, str] | None = None) -> AsyncOpenAI:
    provider = config.get("llm.provider")
    if provider in GENAI_PROVIDERS:  # CR-17: Stellantis GenAI platform
        from champion.core.genai import GenAISetupError

        try:
            if provider == "bedrock":
                from champion.core.bedrock import build_bedrock_client

                return build_bedrock_client(config, env)  # type: ignore[return-value]
            from champion.core.genai import build_guardian_client

            return build_guardian_client(config, env)
        except GenAISetupError as exc:
            raise RuntimeSetupError(str(exc)) from None
    api_key_env = config.get("llm.api_key_env")
    key, _source = get_openai_api_key(config.root, env, api_key_env)
    if key is None:
        raise RuntimeSetupError(
            f"{api_key_env} not found in the environment or .env; run 'champion doctor'"
        )
    http_client = None if config.get("llm.verify_tls") else DefaultAsyncHttpxClient(verify=False)
    return AsyncOpenAI(api_key=key, base_url=config.get("llm.base_url"), http_client=http_client)


def build_model(config: Config, client: AsyncOpenAI, model_id: str | None = None) -> Model:
    """The model ``model_id`` (CR-8: an agent's own model) or llm.model_id, with the API of llm.api."""
    model_id = model_id or config.get("llm.model_id")
    if model_id == PLACEHOLDER_MODEL:
        raise RuntimeSetupError("llm.model_id is not set in config.yaml; run 'champion doctor'")
    from champion.core.tool_names import ToolNameRepair  # CR-20

    if model_api(config) == "chat":
        return ToolNameRepair(OpenAIChatCompletionsModel(model=model_id, openai_client=client))
    return ToolNameRepair(OpenAIResponsesModel(model=model_id, openai_client=client))


def _is_user_message(item: Any) -> bool:
    return isinstance(item, Mapping) and item.get("role") == "user" and item.get("type", "message") == "message"


def keep_last_turns(history: list, new_input: list, max_turns: int) -> list:
    """Session input callback: keep only the last ``max_turns`` earlier turns.

    A turn starts at a user message and includes everything after it (tool
    calls, tool results, the answer), so cutting at a user message never
    separates a tool call from its result.
    """
    starts = [i for i, item in enumerate(history) if _is_user_message(item)]
    if len(starts) > max_turns:
        history = history[starts[-max_turns]:]
    return list(history) + list(new_input)


def make_run_config(config: Config, memory: Any = None) -> RunConfig:
    callback = memory.session_callback() if memory is not None else functools.partial(
        keep_last_turns, max_turns=config.get("orchestration.history_turns"))
    return RunConfig(
        tracing_disabled=not config.get("llm.tracing"),
        trace_include_sensitive_data=False,
        workflow_name="Champion",
        session_input_callback=callback,
        tool_error_formatter=_tool_error_formatter,  # CR-24.12
    )


def _tool_error_formatter(args):
    from champion.tools.guard import tool_error_formatter

    return tool_error_formatter(args)


@dataclass
class TurnUsage:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    def add(self, other: "TurnUsage") -> None:
        self.requests += other.requests
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.total_tokens += other.total_tokens


@dataclass
class TurnResult:
    text: str
    tool_events: list[ToolEvent] = field(default_factory=list)
    usage: TurnUsage = field(default_factory=TurnUsage)
    verbatim: bool = False  # CR-13.1: a specialist's answer shown unchanged; printed as plain text
    answer_id: int | None = None  # CR-24.11: row of the recorded answer (audit database), None if not recorded
    answer_sha256: str = ""  # CR-24.11: SHA-256 of ``text`` as delivered
    answer_note: str = ""  # CR-24.11: why it was not recorded, if it was not


def record_answer(context, turn: TurnResult, route: str) -> TurnResult:
    """CR-24.11: store the final answer exactly as it goes to the interface (chat or TUI print ``turn.text``),
    with task, turn, route and run folders. Off with storage.record_answers: false. A storage problem never
    changes the answer; it is said in ``answer_note``."""
    import hashlib

    turn.answer_sha256 = hashlib.sha256(turn.text.encode("utf-8")).hexdigest()
    audit, config = getattr(context, "audit", None), context.config
    if audit is None or not config.get("storage.record_answers") or not hasattr(audit, "record_answer"):
        return turn
    try:
        turn.answer_id, sha = audit.record_answer(
            text=turn.text, task_id=getattr(context, "task_id", ""), turn=getattr(context, "turn_number", 0),
            route=route, user_request=getattr(context, "user_request", "") or "",
            run_folders=list(getattr(context, "turn_run_folders", None) or []), tokens=turn.usage.total_tokens,
            model_calls=turn.usage.requests, max_chars=int(config.get("storage.answer_max_chars") or 200000),
            retention_days=int(config.get("storage.answer_retention_days") or 0))
        assert sha == turn.answer_sha256
    except Exception as exc:  # noqa: BLE001 - the answer is still shown
        turn.answer_note = f"answer record not written: {type(exc).__name__}: {exc}"[:300]
    return turn


def check_agent_model_names(config: Config) -> None:
    """CR-8, fail closed: every agents.<name>.model_id must name a registered agent or sub-agent
    (also a switched-off one), so a typo never leaves an agent on the wrong model unnoticed."""
    from champion.specialists.registry import registered_specialists

    known = {item.name for spec in registered_specialists() for item in (spec, *spec.members)}
    known.add("script_reviewer")  # M3b: the script reviewer may have its own model
    unknown = sorted(set(agent_model_ids(config)) - known)
    if unknown:
        raise RuntimeSetupError(f"agents.{unknown[0]}.model_id: there is no agent {unknown[0]!r} "
                                f"(agents: {', '.join(sorted(known))}); fix or remove it in config.yaml")


# CR-23.7 (T1.5a; Linux 8 Dec 2026: "how many nodes are there" after a question about a .key file went to the
# Linux agent, which invented a "NODO" method): model files named by the user are remembered; a follow-up about
# model content that names no file gets a Champion note with the last one, for routing and for the specialist.
# F9: MODEL_FILE ("/" or "~" names only) was replaced by champion.policy.model_paths (absolute, relative, bare)
MODEL_CONTENT = re.compile(r"\b(?:nodes?|elements?|parts?|materials?|mats?|sections?|contacts?|includes?|"
                           r"include[- ]files?|keywords?|cards?|sets?|curves?|properties|model|deck|hierarchy)\b",
                           re.IGNORECASE)
RECENT_MODEL_FILES = 3


# T1.5a-MC-W F9 (Linux run #84: "edit that file and remove path ..." after a bare file name): "that file" and
# similar words refer to the last named model; with several named models and an edit request Champion asks.
REFERS = re.compile(r"(?i)\b(?:that|this|the same|same|the)\s+(?:file|deck|model|key\s*file)\b")
EDIT_WORDS = re.compile(r"(?i)\b(?:edit|change|modify|replace|remove|delete|update|rewrite|fix|correct|strip)\b")


def model_note(context, text: str) -> str:
    """CR-23.7 / F9: register the model files named in ``text`` (resolved, canonical); return the note ('' if none)."""
    recent = getattr(context, "recent_model_files", None)
    if recent is None:
        return ""
    from champion.policy.model_paths import describe, register

    context.ambiguous_models = []
    results = register(context, text or "")
    del recent[:-RECENT_MODEL_FILES]
    refers = bool(REFERS.search(text or ""))
    named = list(dict.fromkeys(item.path for item in results if item.path))  # real paths: a link = its file
    mentions = getattr(context, "model_mentions", None)
    if named and mentions is not None:
        mentions.append(named)
        del mentions[:-RECENT_MODEL_FILES]
    if refers and len(named) > 1:  # "compare A and B, then edit that file"
        return ambiguous(context, named)
    if results:
        lines = describe(results)
        return ("\n\n[Champion note, not typed by the user: " + "; ".join(lines) + "]") if lines else ""
    if refers and mentions:  # F9 follow-up: the most recent message that named models decides
        if len(mentions[-1]) > 1:
            return ambiguous(context, mentions[-1])
        last = mentions[-1][0]
    elif recent and MODEL_CONTENT.search(text or ""):
        last = recent[-1]
    else:
        return ""
    original = (getattr(context, "model_references", None) or {}).get(last)
    named_as = f" (the user wrote \"{original}\")" if original and original != last else ""
    return ("\n\n[Champion note, not typed by the user: the model file named earlier in this conversation is "
            f"{last}{named_as}]")


AMBIGUOUS_ANSWER = ("Which model file do you mean? Your message refers to one file, but your last message that named "
                    "model files named {count} of them:\n{names}\nChampion did not pass the request on: no "
                    "specialist, tool or model was used and nothing was changed. Please repeat the request with the "
                    "file name.")


def ambiguous(context, candidates: list[str]) -> str:
    """F9 follow-up: an ambiguous reference - Champion asks itself (see ChampionRuntime.ask); no note."""
    context.ambiguous_models = list(candidates)
    audit = getattr(context, "audit", None)
    if audit is not None:
        audit.record(tool="model_context", arguments={"request": (getattr(context, "user_request", "") or "")[:2000],
                                                      "candidates": list(candidates)},
                     access_level=context.level.name, decision="ask",
                     reason=f"F9: ambiguous reference - {len(candidates)} candidate model files; Champion asks",
                     agent="Champion")
    return ""


def ambiguous_answer(context) -> str:
    known = getattr(context, "model_references", None) or {}
    names = "\n".join(f"  {n}. {path}" + (f" (you wrote \"{known[path]}\")" if known.get(path, path) != path else "")
                      for n, path in enumerate(context.ambiguous_models, 1))
    return AMBIGUOUS_ANSWER.format(count=len(context.ambiguous_models), names=names)


class ChampionRuntime:
    def __init__(self, config: Config, *, model: Model | None = None,
                 env: Mapping[str, str] | None = None,
                 agent_factory: Callable[[Model], Agent] | None = None,
                 level: str | None = None, audit: AuditLog | None = None,
                 access_file: Path | None = None, read: tuple[str, ...] = (), edit: tuple[str, ...] = (),
                 outside: str | None = None) -> None:
        from champion.agents.orchestrator import build_orchestrator
        from champion.specialists.registry import select_specialists

        self.config = config
        self.audit = audit if audit is not None else AuditLog(config.get("storage.audit_db"),
                                                                     config.get("storage.lock_timeout_seconds"))
        self.context = ChampionContext.from_config(config, level=level, audit=self.audit, access_file=access_file,
                                                   read=tuple(read), edit=tuple(edit), outside=outside)
        client = None if model is not None else build_client(config, env)
        self.model = model if model is not None else build_model(config, client)
        self.agent_models: dict[str, str] = {}  # CR-8: agent (tool name) -> its own model, if not llm.model_id
        if agent_factory is not None:
            self.specialists, self.specialist_problems = [], []
            self.agent = agent_factory(self.model)
        else:
            self.specialists, self.specialist_problems = select_specialists(config)
            self._attach_programs(config)
            models = self._agent_models(config, client)
            self.agent = build_orchestrator(self.model, self.specialists, config, models=models)
        self.context.specialists = [spec.tool_name for spec in self.specialists]
        self.context.sub_agents = {spec.tool_name: [m.tool_name for m in spec.members]
                                   for spec in self.specialists if spec.members}
        self.memory = None
        if config.get("memory.enabled"):
            from champion.memory.hook import MemoryHook

            self.memory = MemoryHook(config, self.context.working_directory)
        self.context.memory = self.memory
        self.run_config = make_run_config(config, self.memory)
        self.max_turns = config.get("orchestration.max_steps")
        self.total_usage = TurnUsage()
        self.new_session()

    def _agent_models(self, config: Config, client: AsyncOpenAI | None):
        """CR-8: the model of each specialist and sub-agent (own agents.<name>.model_id, else its group's,
        else llm.model_id), one model object per model ID on the same client. None when every agent
        uses llm.model_id, or when a model was given to the runtime (tests: no client to build others)."""
        check_agent_model_names(config)  # fail closed, also with a given model
        default = config.get("llm.model_id")
        for spec in self.specialists:
            for item, parent in ((spec, None), *((member, spec) for member in spec.members)):
                model_id = agent_model_id(config, item.name, parent.name if parent else None)
                if model_id != default:
                    self.agent_models[item.tool_name] = model_id
        if not self.agent_models or client is None:
            self.agent_models = {} if client is None else self.agent_models
            return None
        built: dict[str, Model] = {}

        def models(spec, parent) -> Model:
            model_id = agent_model_id(config, spec.name, parent.name if parent else None)
            if model_id == default:
                return self.model
            if model_id not in built:
                built[model_id] = build_model(config, client, model_id)
            return built[model_id]
        return models

    def _attach_programs(self, config: Config) -> None:
        """M2: add the user's trusted programs to their agents; a failure here never stops Champion."""
        self.program_tools: list[str] = []  # "program_x (agent)", shown at chat start
        try:
            from champion.programs.tools import attach_program_tools

            from champion.specialists.base import walk_specs

            self.specialists, problems = attach_program_tools(config, self.specialists,
                                                              self.context.working_directory)
            self.program_tools = [f"{name} ({item.name})" for spec in self.specialists
                                  for item in walk_specs(spec) for name in item.tool_names
                                  if name.startswith(("program_", "programs_"))]
        except Exception as exc:  # noqa: BLE001 - reported at start, Champion still runs
            problems = [f"programs not offered: {type(exc).__name__}: {exc}"]
        self.specialist_problems = [*self.specialist_problems, *problems]

    def new_session(self) -> None:
        self.session = SQLiteSession(f"champion-{uuid.uuid4().hex}")  # in memory only
        self.notes: list[str] = []
        if getattr(self, "memory", None) is not None:
            self.memory.new_session(self.session.session_id)

    def add_note(self, note: str) -> None:
        """Tell the model about something the user did outside the conversation (for
        example /undo), so it does not rely on file contents from earlier turns."""
        self.notes.append(note)

    def pending_notes(self) -> str:
        if not self.notes:
            return ""
        lines = "\n".join(f"- {note}" for note in self.notes)
        self.notes = []
        return ("[Note from the Champion chat, not typed by the user: since the last answer\n"
                f"{lines}\nEarlier file contents, values and diffs in this conversation may be out of date.]\n\n")

    def routed_agent(self, text: str) -> Agent:
        """CR-14: the orchestrator for this turn. When the user's message matches a specialist's
        route_patterns, its first model call must call that specialist (tool_choice; the SDK resets
        it after the first tool call). ``self.route`` is the choice, None when the model decides."""
        from champion.agents.orchestrator import enabled_tool_names, route_choice

        self.route = None
        routes = getattr(self.agent, "champion_routes", ())
        if (not routes or not self.config.get("orchestration.route_first_call")
                or self.config.get("orchestration.route_mode") != "tool_choice"):  # CR-16: direct is done before
            return self.agent
        self.route = route_choice(text, routes, enabled_tool_names(self.agent, self.context))
        if self.route is None:
            return self.agent
        settings = self.agent.model_settings.resolve(ModelSettings(tool_choice=self.route))
        return self.agent.clone(model_settings=settings, reset_tool_choice=True)

    def model_bypass(self, text: str) -> str | None:
        """T1.5a-MC-W P6.2 (Delta 7b W5): the refusal of a request to change an engineering model file with a
        generic editing tool (sed, awk, perl -i, file_edit, file_write, the Linux specialist), or None. Champion
        refuses it itself: no specialist, tool or model is called; the block is audited. The user's words are
        kept unchanged (session, answer record, user_request). The trusted write path is not changed."""
        from champion.policy.model_bypass import model_bypass

        refused = model_bypass(text)
        if refused is not None and self.audit is not None:
            self.audit.record(tool="model_bypass_guard", arguments={"request": text[:2000]},
                              access_level=self.context.level.name, decision="block",
                              reason="generic-tool edit of an engineering model file", agent="Champion")
        return refused

    async def direct_answer(self, text: str, recorder: ToolEventRecorder) -> str | None:
        """CR-15: the reply when exactly one direct answer matches and its tool succeeds; Champion
        runs the tool itself (guarded and audited by the tool), no model is called. None otherwise."""
        import json
        import time
        from types import SimpleNamespace

        from agents.tool_context import ToolContext
        from agents.usage import Usage

        from champion.agents.orchestrator import DIRECT_FAILED, DIRECT_HEADER, direct_choice, enabled_tool_names

        entries = getattr(self.agent, "champion_direct", ())
        if not entries or not self.config.get("orchestration.direct_answers"):
            return None
        hit = direct_choice(text, entries, enabled_tool_names(self.agent, self.context), self.context)
        if hit is None:
            return None
        agent, tool, arguments = hit
        raw = json.dumps(arguments)
        recorder.direct_call(agent, tool.name, raw)
        started = time.monotonic()
        ctx = ToolContext(self.context, usage=Usage(), tool_name=tool.name, tool_call_id=f"direct-{uuid.uuid4().hex}",
                          tool_arguments=raw, agent=SimpleNamespace(name=agent))
        result = str(await tool.on_invoke_tool(ctx, raw))
        recorder.direct_result(agent, tool.name, raw, result, time.monotonic() - started)
        final = any(direct.final for _, name, direct, entry in entries if name == agent and entry is tool)
        if not result.strip() or (result.lstrip().startswith(DIRECT_FAILED) and not final):
            return None  # the models answer (they see the same tools)
        return f"{DIRECT_HEADER.format(agent=agent, tool=tool.name)}\n{result}"

    async def direct_route(self, text: str, recorder: ToolEventRecorder, changes_before: int):
        """CR-16 (Linux 29 Nov 2026: the orchestrator rewrote the task every time, "MAT_ADD_EROSION",
        "two nodes and one quad element"; atlas/gpt-oss-120b ignores tool_choice): when the user's message
        matches exactly one specialist's route_patterns (orchestration.route_mode: direct), Champion calls
        that specialist itself with the user's words as the task and shows its answer under a fixed
        header; the orchestrator model is not called. Returns (reply, verbatim, usage) or None."""
        import json
        import time
        from types import SimpleNamespace

        from agents.tool_context import ToolContext
        from agents.usage import Usage

        from champion.agents.orchestrator import (DECLINED_ANSWER, ORCHESTRATOR_NAME, REQUIRED, ROUTE_HEADER,
                                                  enabled_tool_names, route_choice, verbatim_reply)

        routes = getattr(self.agent, "champion_routes", ())
        if (not routes or not self.config.get("orchestration.route_first_call")
                or self.config.get("orchestration.route_mode") != "direct"):
            return None
        name = route_choice(text, routes, enabled_tool_names(self.agent, self.context))
        tool = next((t for t in self.agent.tools if getattr(t, "name", "") == name), None)
        if name in (None, REQUIRED) or tool is None:
            return None  # no match or several: the model decides
        self.route = name
        raw = json.dumps({"input": text}, ensure_ascii=False)
        recorder.direct_call(ORCHESTRATOR_NAME, name, raw)
        started = time.monotonic()
        ctx = ToolContext(self.context, usage=Usage(), tool_name=name, tool_call_id=f"route-{uuid.uuid4().hex}",
                          tool_arguments=raw, agent=SimpleNamespace(name=ORCHESTRATOR_NAME))
        result = str(await tool.on_invoke_tool(ctx, raw))
        recorder.direct_result(ORCHESTRATOR_NAME, name, raw, result, time.monotonic() - started)
        used = ctx.usage
        usage = TurnUsage(used.requests, used.input_tokens, used.output_tokens, used.total_tokens)
        verbatim = verbatim_reply(self.context, [name], changes_before)  # CR-13: e.g. PyDyna/Keyword
        if verbatim is not None:
            return verbatim, True, usage
        if result == DECLINED_ANSWER or result.startswith(("ERROR:", "BLOCKED:")):
            return result, False, usage  # a "no", a failed specialist (CR-11 says why) or a block
        entries = getattr(self.context, "turn_results", None) or []
        agent = entries[-1].get("agent") if entries else name
        return f"{ROUTE_HEADER.format(agent=agent)}\n\n{result}", False, usage

    async def ask(self, text: str, on_tool_event: Callable[[ToolEvent], None] | None = None) -> TurnResult:
        begin_turn(self.context, text)  # CR-12 user_request word for word; CR-24.2 task kept on a confirmation
        self.context.relay = {}
        self.context.turn_results = []  # CR-13
        self.context.specialist_failures = []  # CR-22
        self.context.blocked_edits = []  # F10
        changes_before = self.audit.change_count() if self.audit is not None else 0
        note = model_note(self.context, text)  # CR-23.7
        typed = self.pending_notes() + text  # P6.2/F9: a refused request is kept without Champion's note
        text = typed + note
        recorder = ToolEventRecorder(on_tool_event)
        self.context.recorder = recorder  # specialists' nested tool calls report here
        self.context.declined = set()  # a "no" holds for the rest of this turn
        memory = self.memory
        if memory is not None:
            memory.start_request(text, agent=getattr(self.agent, "name", "") or "Champion",
                                 access=self.context.level.describe())
        status, error = "failed", ""
        try:
            route_text = routing_request(self.context)  # CR-24.10: original task on confirmation
            refused = self.model_bypass(route_text)  # T1.5a-MC-W P6.2: before any specialist or model
            if refused is None and getattr(self.context, "ambiguous_models", None):
                refused = ambiguous_answer(self.context)  # F9 follow-up: ask, no model, no tool, no approval
            if refused is not None:
                refused = enforce_result_notices(self.context, refused)
                await self.session.add_items([{"role": "user", "content": typed},
                                              {"role": "assistant", "content": refused}])
                status = "done"
                return record_answer(self.context, TurnResult(text=refused, tool_events=recorder.events,
                                                              usage=TurnUsage(), verbatim=True),
                                     "ask" if getattr(self.context, "ambiguous_models", None) else "blocked")
            direct = await self.direct_answer(route_text, recorder)  # CR-15: no model
            if direct is not None:
                direct = enforce_result_notices(self.context, direct)
                await self.session.add_items([{"role": "user", "content": text},
                                              {"role": "assistant", "content": direct}])
                status = "done"
                return record_answer(self.context, TurnResult(text=direct, tool_events=recorder.events,
                                                              usage=TurnUsage(), verbatim=True), "direct")
            routed = await self.direct_route(route_text + note, recorder, changes_before)  # CR-16
            if routed is not None:
                reply, verbatim, usage = routed
                reply = enforce_result_notices(self.context, reply)
                await self.session.add_items([{"role": "user", "content": text},
                                              {"role": "assistant", "content": reply}])
                status = "done"
                self.total_usage.add(usage)
                return record_answer(self.context, TurnResult(text=reply, tool_events=recorder.events, usage=usage,
                                                              verbatim=verbatim), "routed")
            result = await Runner.run(
                self.routed_agent(route_text + note),
                text,
                context=self.context,
                max_turns=self.max_turns,
                hooks=recorder,
                run_config=self.run_config,
                session=self.session,
            )
            status = "done"
        except (KeyboardInterrupt, asyncio.CancelledError):
            status, error = "cancelled", "cancelled by the user (Ctrl-C)"
            raise
        except BaseException as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self.context.recorder = None
            if memory is not None:
                memory.finish_request(status, error)
        raw = result.context_wrapper.usage
        usage = TurnUsage(raw.requests, raw.input_tokens, raw.output_tokens, raw.total_tokens)
        if memory is not None:
            self._summary_usage = TurnUsage()
            await memory.summarize_dropped(self._call_summary_model)
            usage.add(self._summary_usage)
        self.total_usage.add(usage)
        from champion.agents.orchestrator import verbatim_reply

        called = [getattr(item.raw_item, "name", "") for item in result.new_items
                  if getattr(item, "type", "") == "tool_call_item"]
        text = verbatim_reply(self.context, called, changes_before)  # CR-13: None = Champion's synthesis
        verbatim = text is not None
        if text is None:
            text = str(result.final_output)
        if not called:  # CR-14: say so when no specialist or tool was used
            from champion.agents.orchestrator import NO_TOOL_NOTE

            text = f"{text.rstrip()}\n\n{NO_TOOL_NOTE}"
        text = enforce_result_notices(self.context, text)
        from champion.policy.blocked_edits import final_answer

        text = final_answer(self.context, text)  # F10: no shell bypass of model_edit after a refused model edit
        return record_answer(self.context, TurnResult(text=text, tool_events=recorder.events, usage=usage,
                                                      verbatim=verbatim), "orchestrator")

    async def _call_summary_model(self, instructions: str, text: str) -> str:
        """One model call without tools for an L2 summary (same model, tracing as the main run)."""
        agent = Agent(name="Champion summary", instructions=instructions, model=self.model)
        result = await Runner.run(agent, text, max_turns=1, run_config=RunConfig(
            tracing_disabled=not self.config.get("llm.tracing"), trace_include_sensitive_data=False,
            workflow_name="Champion summary"))
        raw = result.context_wrapper.usage
        self._summary_usage.add(TurnUsage(raw.requests, raw.input_tokens, raw.output_tokens, raw.total_tokens))
        return str(result.final_output)
