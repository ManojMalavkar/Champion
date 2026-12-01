"""CR-17: AWS Bedrock (Stellantis GenAI platform) behind the Agents SDK's Chat Completions model.

``BedrockChatClient`` stands in for ``AsyncOpenAI``: ``OpenAIChatCompletionsModel`` calls
``client.chat.completions.create(**kwargs)`` and gets a ``ChatCompletion`` back. Here that call is mapped
to one Bedrock Converse call (``bedrock-runtime`` ``converse``) and the answer is mapped back:

* messages: ``system`` -> ``system``; ``user`` / ``assistant`` text -> text blocks; assistant
  ``tool_calls`` -> ``toolUse`` blocks; ``tool`` messages -> ``toolResult`` blocks in a user message.
  Neighbouring messages of the same role are merged (Converse wants user and assistant in turn) and the
  conversation starts with a user message;
* tools -> ``toolConfig.tools[].toolSpec`` (JSON schema as is); ``tool_choice`` auto / required / one
  tool -> ``auto`` / ``any`` / ``tool`` (``none``: no tool choice is sent);
* ``max_tokens`` / ``temperature`` / ``top_p`` -> ``inferenceConfig`` (``genai.bedrock.max_tokens`` when
  the agent sets none);
* the answer: text blocks -> ``content``, ``toolUse`` -> ``tool_calls`` (JSON arguments), ``stopReason`` ->
  ``finish_reason``, ``usage`` -> ``CompletionUsage``.

Not supported (refused with a clear error): streaming, structured output (``response_format``) and
non-text content such as images. Other Chat Completions options (store, metadata, reasoning_effort ...)
have no Converse field and are left out.

The boto3 client is made as in the onboarding notebook: no AWS signature (``UNSIGNED``), the mTLS client
certificate, and an ``Authorization: Bearer`` header with the PingFederate token added before each request.
The blocking ``converse`` call runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Callable, Mapping

from openai.types.chat import ChatCompletion

from champion.core.config import Config
from champion.core.genai import GenAISetupError, PingFedToken, bedrock_url, cert_files, make_token, server_verify

STOP_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "content_filtered": "content_filter",
    "guardrail_intervened": "content_filter",
}
EARLIER_OMITTED = "(earlier conversation omitted)"


class BedrockRequestError(ValueError):
    """A request Champion cannot map to the Converse API."""


def _given(value: Any) -> bool:
    """False for None and for the OpenAI client's ``omit`` / ``NOT_GIVEN`` markers."""
    if value is None:
        return False
    from openai import NotGiven, Omit

    return not isinstance(value, (Omit, NotGiven))


def _text_of(content: Any, where: str) -> str:
    """Text of a Chat Completions content (a string or a list of text parts)."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = []
        for part in content:
            if isinstance(part, Mapping) and part.get("type") in ("text", "input_text", "output_text"):
                texts.append(str(part.get("text") or ""))
            elif isinstance(part, Mapping) and part.get("type") == "refusal":
                texts.append(str(part.get("refusal") or ""))
            else:
                kind = part.get("type") if isinstance(part, Mapping) else type(part).__name__
                raise BedrockRequestError(f"{where}: content of type {kind!r} is not supported with Bedrock "
                                          "(text only)")
        return "\n".join(t for t in texts if t)
    raise BedrockRequestError(f"{where}: content of type {type(content).__name__} is not supported")


def _arguments(raw: Any, name: str) -> dict:
    if isinstance(raw, Mapping):
        return dict(raw)
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        raise BedrockRequestError(f"tool call {name}: arguments are not JSON") from None
    if not isinstance(value, dict):
        raise BedrockRequestError(f"tool call {name}: arguments must be a JSON object")
    return value


def to_converse(messages: list[Mapping[str, Any]]) -> tuple[list[dict], list[dict]]:
    """Chat Completions messages -> (Converse ``system``, Converse ``messages``)."""
    system: list[dict] = []
    turns: list[dict] = []

    def add(role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(blocks)
        else:
            turns.append({"role": role, "content": blocks})

    for index, message in enumerate(messages):
        role = message.get("role")
        where = f"message {index} ({role})"
        if role in ("system", "developer"):
            text = _text_of(message.get("content"), where)
            if text.strip():
                system.append({"text": text})
        elif role == "user":
            text = _text_of(message.get("content"), where)
            add("user", [{"text": text}] if text.strip() else [])
        elif role == "assistant":
            text = _text_of(message.get("content"), where)
            blocks: list[dict] = [{"text": text}] if text.strip() else []
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                name = function.get("name") or ""
                blocks.append({"toolUse": {"toolUseId": call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                                           "name": name,
                                           "input": _arguments(function.get("arguments"), name)}})
            add("assistant", blocks)
        elif role == "tool":
            text = _text_of(message.get("content"), where)
            add("user", [{"toolResult": {"toolUseId": message.get("tool_call_id") or "",
                                         "content": [{"text": text if text.strip() else "(no output)"}]}}])
        else:
            raise BedrockRequestError(f"{where}: role {role!r} is not supported with Bedrock")
    if turns and turns[0]["role"] != "user":
        turns.insert(0, {"role": "user", "content": [{"text": EARLIER_OMITTED}]})
    return system, turns


def to_tool_config(tools: Any, tool_choice: Any) -> dict | None:
    if not _given(tools) or not tools:
        return None
    specs = []
    for tool in tools:
        if tool.get("type") != "function":
            raise BedrockRequestError(f"tool of type {tool.get('type')!r} is not supported with Bedrock")
        function = tool.get("function") or {}
        spec: dict[str, Any] = {"name": function.get("name"),
                                "inputSchema": {"json": function.get("parameters") or {"type": "object",
                                                                                         "properties": {}}}}
        if function.get("description"):
            spec["description"] = function["description"]
        specs.append({"toolSpec": spec})
    config: dict[str, Any] = {"tools": specs}
    if _given(tool_choice):
        if tool_choice == "auto":
            config["toolChoice"] = {"auto": {}}
        elif tool_choice == "required":
            config["toolChoice"] = {"any": {}}
        elif isinstance(tool_choice, Mapping) and tool_choice.get("type") == "function":
            config["toolChoice"] = {"tool": {"name": (tool_choice.get("function") or {}).get("name")}}
        # "none": Converse has no such choice; the tools stay (earlier toolUse blocks need them)
    return config


def build_request(kwargs: Mapping[str, Any], default_max_tokens: int | None) -> dict:
    """The keyword arguments of ``chat.completions.create`` -> the keyword arguments of ``converse``."""
    if kwargs.get("stream") is True:
        raise BedrockRequestError("streaming is not supported with Bedrock")
    if _given(kwargs.get("response_format")):
        raise BedrockRequestError("structured output (response_format) is not supported with Bedrock")
    system, messages = to_converse(list(kwargs.get("messages") or []))
    request: dict[str, Any] = {"modelId": kwargs["model"], "messages": messages}
    if system:
        request["system"] = system
    inference: dict[str, Any] = {}
    max_tokens = kwargs.get("max_tokens")
    if not _given(max_tokens):
        max_tokens = kwargs.get("max_completion_tokens")
    if _given(max_tokens):
        inference["maxTokens"] = int(max_tokens)
    elif default_max_tokens:
        inference["maxTokens"] = int(default_max_tokens)
    if _given(kwargs.get("temperature")):
        inference["temperature"] = float(kwargs["temperature"])
    if _given(kwargs.get("top_p")):
        inference["topP"] = float(kwargs["top_p"])
    stop = kwargs.get("stop")
    if _given(stop):
        inference["stopSequences"] = [stop] if isinstance(stop, str) else list(stop)
    if inference:
        request["inferenceConfig"] = inference
    tool_config = to_tool_config(kwargs.get("tools"), kwargs.get("tool_choice"))
    if tool_config is None and any("toolUse" in block or "toolResult" in block
                                   for turn in messages for block in turn["content"]):
        tool_config = {"tools": _tools_from_history(messages)}  # Converse needs toolConfig with tool blocks
    if tool_config is not None:
        request["toolConfig"] = tool_config
    return request


def _tools_from_history(messages: list[dict]) -> list[dict]:
    names = dict.fromkeys(block["toolUse"]["name"] for turn in messages for block in turn["content"]
                          if "toolUse" in block)
    return [{"toolSpec": {"name": name, "inputSchema": {"json": {"type": "object", "properties": {}}}}}
            for name in names]


def to_chat_completion(response: Mapping[str, Any], model: str) -> ChatCompletion:
    """A Converse answer -> ``ChatCompletion``."""
    message = ((response.get("output") or {}).get("message") or {})
    texts, tool_calls = [], []
    for block in message.get("content") or []:
        if "text" in block:
            texts.append(block["text"])
        elif "toolUse" in block:
            use = block["toolUse"]
            tool_calls.append({"id": use.get("toolUseId") or f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                               "function": {"name": use.get("name") or "",
                                            "arguments": json.dumps(use.get("input") or {}, ensure_ascii=False)}})
        # reasoningContent and other blocks are not passed on
    finish = STOP_REASONS.get(response.get("stopReason") or "", "stop")
    if tool_calls:
        finish = "tool_calls"
    usage = response.get("usage") or {}
    prompt, completion = int(usage.get("inputTokens") or 0), int(usage.get("outputTokens") or 0)
    request_id = ((response.get("ResponseMetadata") or {}).get("RequestId")) or uuid.uuid4().hex
    return ChatCompletion.model_validate({
        "id": f"bedrock-{request_id}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "finish_reason": finish,
                     "message": {"role": "assistant", "content": "".join(texts) if texts else None,
                                 "tool_calls": tool_calls or None}}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                  "total_tokens": int(usage.get("totalTokens") or prompt + completion)},
    })


class _Completions:
    def __init__(self, owner: "BedrockChatClient") -> None:
        self._owner = owner

    async def create(self, **kwargs: Any) -> ChatCompletion:
        request = build_request(kwargs, self._owner.default_max_tokens)
        response = await asyncio.to_thread(self._owner.converse, **request)
        return to_chat_completion(response, kwargs["model"])


class _Chat:
    def __init__(self, owner: "BedrockChatClient") -> None:
        self.completions = _Completions(owner)


class BedrockChatClient:
    """The part of ``AsyncOpenAI`` that ``OpenAIChatCompletionsModel`` uses, on top of Bedrock Converse."""

    def __init__(self, converse: Callable[..., Mapping[str, Any]], *, base_url: str,
                 default_max_tokens: int | None = None) -> None:
        self.converse = converse
        self.base_url = base_url  # read by the SDK (tracing, "is this api.openai.com?")
        self.default_max_tokens = default_max_tokens
        self.chat = _Chat(self)

    def __repr__(self) -> str:
        return f"BedrockChatClient({self.base_url!r})"


def make_boto3_client(config: Config, token: PingFedToken, *, read_timeout: int | None = None,
                      max_attempts: int | None = None):
    """The ``bedrock-runtime`` client of the onboarding notebook: no AWS signature, mTLS, bearer token."""
    try:
        import boto3
        from botocore import UNSIGNED
        from botocore.config import Config as BotoConfig
    except ImportError:
        raise GenAISetupError("llm.provider bedrock needs boto3: pip install -e '.[bedrock]'") from None
    cert, key = cert_files(config)
    client = boto3.client(
        "bedrock-runtime",
        region_name=config.get("genai.bedrock.region"),
        endpoint_url=bedrock_url(config),
        verify=server_verify(config),
        config=BotoConfig(signature_version=UNSIGNED, client_cert=(str(cert), str(key)),
                          read_timeout=read_timeout or config.get("genai.bedrock.read_timeout_seconds"),
                          retries={"max_attempts": max_attempts if max_attempts is not None else 3,
                                   "mode": "standard"}),
    )

    def add_token(request, **_kwargs):
        request.headers["Authorization"] = f"Bearer {token.get()}"

    client.meta.events.register("before-sign.bedrock-runtime.*", add_token)
    return client


def build_bedrock_client(config: Config, env: Mapping[str, str] | None = None, *,
                         post: Callable[..., Any] | None = None, read_timeout: int | None = None,
                         max_attempts: int | None = None) -> BedrockChatClient:
    token = make_token(config, env, post=post)
    boto = make_boto3_client(config, token, read_timeout=read_timeout, max_attempts=max_attempts)
    return BedrockChatClient(boto.converse, base_url=bedrock_url(config),
                             default_max_tokens=config.get("genai.bedrock.max_tokens"))
