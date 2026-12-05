"""CR-17: llm.provider bedrock and guardian (Stellantis GenAI platform).

No test reaches the real gateway: the token server, boto3's HTTP layer and Converse are faked.
"""

import asyncio
import json
import os
import shutil
import subprocess

import pytest
from agents import Agent, OpenAIChatCompletionsModel, RunConfig, Runner, function_tool
from openai import omit

from champion import doctor
from champion.core import bedrock, genai
from champion.core.config import ConfigError, load_config, model_api
from champion.core.runtime import RuntimeSetupError, build_client, build_model

SECRET = "s3cr3t-value-never-shown"
ENV = {"GENAI_CLIENT_ID": "client-1", "GENAI_CLIENT_SECRET": SECRET, "GENAI_API_KEY": "apikey-" + SECRET}


def make_config(tmp_path, provider="bedrock", genai_yaml="  environment: preprod\n", llm="", certs=True):
    folder = tmp_path / "config"
    folder.mkdir(exist_ok=True)
    if certs:
        (tmp_path / "cert.pem").write_text("cert")
        (tmp_path / "key.pem").write_text("key")
        genai_yaml += "  cert_file: cert.pem\n  key_file: key.pem\n"
    (folder / "config.yaml").write_text(
        f"llm:\n  provider: {provider}\n  model_id: us.anthropic.claude-opus-4-6-v1\n{llm}genai:\n{genai_yaml}")
    return load_config(folder / "config.yaml", env={}, cwd=tmp_path)


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class FakePost:
    def __init__(self, *responses):
        self.responses = list(responses) or [FakeResponse(200, {"access_token": "tok-1", "expires_in": 3599})]
        self.calls = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses[min(len(self.calls), len(self.responses)) - 1]


# ------------------------------------------------------------------ config

def test_bedrock_config_defaults_and_chat_api(tmp_path):
    config = make_config(tmp_path)
    assert config.get("llm.provider") == "bedrock" and model_api(config) == "chat"
    assert genai.bedrock_url(config) == genai.BEDROCK_URLS["preprod"]
    assert genai.token_url(config) == genai.TOKEN_URLS["preprod"]
    assert config.get("genai.cert_file") == str(tmp_path / "cert.pem")  # relative to the project root
    guardian = make_config(tmp_path, "guardian", "  environment: ' PROD '\n")
    assert guardian.get("genai.environment") == "prod" and model_api(guardian) == "chat"
    assert genai.guardian_url(guardian) == "https://eu.prod.guardian.stla-azu.net"


def test_environment_is_required_and_checked(tmp_path):
    with pytest.raises(ConfigError, match="genai.environment must be set"):
        make_config(tmp_path, genai_yaml="")
    with pytest.raises(ConfigError, match="genai.environment must be preprod or prod"):
        make_config(tmp_path, genai_yaml="  environment: test\n")


@pytest.mark.parametrize("llm, message", [
    ("  base_url: https://x.example/v1\n", "llm.base_url must be empty"),
    ("  api: responses\n", "llm.api: responses is not possible"),
    ("  tracing: true\n", "llm.tracing must be false"),
])
def test_refused_llm_settings(tmp_path, llm, message):
    with pytest.raises(ConfigError, match=message):
        make_config(tmp_path, "guardian", llm=llm)


def test_cert_and_key_required(tmp_path):
    with pytest.raises(ConfigError, match="genai.cert_file and genai.key_file"):
        make_config(tmp_path, certs=False)


def test_other_providers_ignore_genai_section(tmp_path):
    config = make_config(tmp_path, "openai", genai_yaml="  environment: null\n", certs=False)
    assert config.get("llm.provider") == "openai" and model_api(config) == "responses"


# ------------------------------------------------------------------ token

def test_token_fetched_once_and_renewed_before_expiry(tmp_path):
    now = [1000.0]
    post = FakePost(FakeResponse(200, {"access_token": "tok-1", "expires_in": 3600}),
                    FakeResponse(200, {"access_token": "tok-2", "expires_in": 3600}))
    token = genai.PingFedToken("https://idfed/x", genai.GenAISecrets("id", SECRET, None), "prd:ge1",
                               post=post, clock=lambda: now[0])
    assert token.get() == "tok-1" and token.get() == "tok-1" and token.fetches == 1
    url, kwargs = post.calls[0]
    assert kwargs["data"] == {"client_id": "id", "client_secret": SECRET, "grant_type": "client_credentials",
                              "scope": "prd:ge1"}
    now[0] += 3600 - genai.REFRESH_SECONDS - 1
    assert token.get() == "tok-1"
    now[0] += 2  # inside the 120 s before expiry
    assert token.get() == "tok-2" and token.fetches == 2
    assert SECRET not in repr(token) and SECRET not in repr(genai.GenAISecrets("id", SECRET, None))


def test_token_errors_never_show_secrets():
    secrets = genai.GenAISecrets("id", SECRET, None)
    refused = genai.PingFedToken("https://idfed/x", secrets, "s", post=FakePost(
        FakeResponse(401, {"error": "invalid_client", "error_description": SECRET})))
    with pytest.raises(genai.GenAISetupError) as info:
        refused.get()
    assert "HTTP 401, invalid_client" in str(info.value) and SECRET not in str(info.value)

    def broken(url, **kwargs):
        raise OSError(f"connect failed {kwargs['data']}")
    with pytest.raises(genai.GenAISetupError) as info:
        genai.PingFedToken("https://idfed/x", secrets, "s", post=broken).get()
    assert "OSError" in str(info.value) and SECRET not in str(info.value)
    assert info.value.__cause__ is None


def test_missing_secrets_named_not_shown(tmp_path):
    config = make_config(tmp_path, "guardian")
    with pytest.raises(genai.GenAISetupError, match="GENAI_API_KEY not found"):
        genai.load_secrets(config, {"GENAI_CLIENT_ID": "a", "GENAI_CLIENT_SECRET": SECRET})
    (tmp_path / ".env").write_text("".join(f"{k}={v}\n" for k, v in ENV.items()))
    secrets = genai.load_secrets(config, {})
    assert secrets.api_key == "apikey-" + SECRET and secrets.client_id == "client-1"
    assert genai.find_secrets(config, {}) == {name: ".env" for name in ENV}


# ------------------------------------------------------------------ Converse mapping

def test_messages_to_converse():
    system, turns = bedrock.to_converse([
        {"role": "system", "content": "Be short."},
        {"role": "user", "content": [{"type": "text", "text": "List files"}]},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "ls", "arguments": '{"path": "."}'}},
            {"id": "c2", "type": "function", "function": {"name": "pwd", "arguments": ""}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "a.k"},
        {"role": "tool", "tool_call_id": "c2", "content": ""},
        {"role": "assistant", "content": "One file."},
    ])
    assert system == [{"text": "Be short."}]
    assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant"]
    assert turns[1]["content"] == [{"toolUse": {"toolUseId": "c1", "name": "ls", "input": {"path": "."}}},
                                   {"toolUse": {"toolUseId": "c2", "name": "pwd", "input": {}}}]
    assert turns[2]["content"] == [  # both results in one user message
        {"toolResult": {"toolUseId": "c1", "content": [{"text": "a.k"}]}},
        {"toolResult": {"toolUseId": "c2", "content": [{"text": "(no output)"}]}}]


def test_conversation_starts_with_user_and_images_refused():
    _system, turns = bedrock.to_converse([{"role": "assistant", "content": "Hi"}, {"role": "user", "content": "x"}])
    assert turns[0] == {"role": "user", "content": [{"text": bedrock.EARLIER_OMITTED}]}
    with pytest.raises(bedrock.BedrockRequestError, match="image_url"):
        bedrock.to_converse([{"role": "user", "content": [{"type": "image_url", "image_url": {}}]}])


TOOL = {"type": "function", "function": {"name": "ls", "description": "List",
                                         "parameters": {"type": "object", "properties": {}}}}


@pytest.mark.parametrize("choice, expected", [
    ("auto", {"auto": {}}), ("required", {"any": {}}),
    ({"type": "function", "function": {"name": "ls"}}, {"tool": {"name": "ls"}}), ("none", None), (omit, None),
])
def test_tools_and_tool_choice(choice, expected):
    request = bedrock.build_request({"model": "m", "messages": [{"role": "user", "content": "x"}],
                                     "tools": [TOOL], "tool_choice": choice}, 8192)
    assert request["toolConfig"]["tools"] == [{"toolSpec": {"name": "ls", "description": "List",
                                                            "inputSchema": {"json": TOOL["function"]["parameters"]}}}]
    assert request["toolConfig"].get("toolChoice") == expected


def test_request_options():
    base = {"model": "m", "messages": [{"role": "user", "content": "x"}], "tools": omit, "temperature": omit,
            "max_tokens": omit, "store": omit, "metadata": omit, "extra_headers": {"User-Agent": "sdk"}}
    assert bedrock.build_request(base, 8192) == {"modelId": "m", "messages": [{"role": "user",
                                                                            "content": [{"text": "x"}]}],
                                                 "inferenceConfig": {"maxTokens": 8192}}
    request = bedrock.build_request({**base, "max_tokens": 16, "temperature": 0.2, "top_p": 0.9}, 8192)
    assert request["inferenceConfig"] == {"maxTokens": 16, "temperature": 0.2, "topP": 0.9}
    with pytest.raises(bedrock.BedrockRequestError, match="streaming"):
        bedrock.build_request({**base, "stream": True}, None)
    with pytest.raises(bedrock.BedrockRequestError, match="response_format"):
        bedrock.build_request({**base, "response_format": {"type": "json_schema"}}, None)


def test_history_with_tool_blocks_keeps_a_tool_config():
    request = bedrock.build_request({"model": "m", "tools": omit, "messages": [
        {"role": "user", "content": "x"},
        {"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "ls", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"}]}, None)
    assert [t["toolSpec"]["name"] for t in request["toolConfig"]["tools"]] == ["ls"]


def test_converse_answer_to_chat_completion():
    completion = bedrock.to_chat_completion({
        "output": {"message": {"role": "assistant", "content": [
            {"text": "Listing."}, {"toolUse": {"toolUseId": "t1", "name": "ls", "input": {"path": "/d"}}}]}},
        "stopReason": "tool_use", "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
        "ResponseMetadata": {"RequestId": "r1"}}, "m")
    choice = completion.choices[0]
    assert choice.finish_reason == "tool_calls" and choice.message.content == "Listing."
    call = choice.message.tool_calls[0]
    assert (call.id, call.function.name, json.loads(call.function.arguments)) == ("t1", "ls", {"path": "/d"})
    assert (completion.usage.prompt_tokens, completion.usage.completion_tokens, completion.usage.total_tokens) == (
        10, 5, 15)
    text = bedrock.to_chat_completion({"output": {"message": {"content": [{"text": "Hi"}]}},
                                       "stopReason": "max_tokens"}, "m")
    assert text.choices[0].finish_reason == "length" and text.choices[0].message.tool_calls is None


# ------------------------------------------------------------------ end to end through the Agents SDK

def test_agent_runs_a_tool_through_bedrock():
    requests = []
    ran = []

    def converse(**request):
        requests.append(json.loads(json.dumps(request)))
        if len(requests) == 1:
            return {"output": {"message": {"role": "assistant", "content": [
                {"toolUse": {"toolUseId": "t1", "name": "count_files", "input": {"folder": "/runs"}}}]}},
                "stopReason": "tool_use", "usage": {"inputTokens": 50, "outputTokens": 10, "totalTokens": 60}}
        return {"output": {"message": {"role": "assistant", "content": [{"text": "There are 3 files."}]}},
                "stopReason": "end_turn", "usage": {"inputTokens": 70, "outputTokens": 6, "totalTokens": 76}}

    @function_tool
    def count_files(folder: str) -> str:
        """Count the files in a folder."""
        ran.append(folder)
        return "3"

    client = bedrock.BedrockChatClient(converse, base_url=genai.BEDROCK_URLS["preprod"], default_max_tokens=8192)
    agent = Agent(name="Champion", instructions="Use tools.", tools=[count_files],
                  model=OpenAIChatCompletionsModel(model="us.anthropic.claude-opus-4-6-v1", openai_client=client))
    result = asyncio.run(Runner.run(agent, "How many files in /runs?", max_turns=4,
                                    run_config=RunConfig(tracing_disabled=True)))
    assert result.final_output == "There are 3 files." and ran == ["/runs"]
    first, second = requests
    assert first["system"] == [{"text": "Use tools."}] and first["modelId"] == "us.anthropic.claude-opus-4-6-v1"
    assert first["toolConfig"]["tools"][0]["toolSpec"]["name"] == "count_files"
    assert [t["role"] for t in second["messages"]] == ["user", "assistant", "user"]
    assert second["messages"][2]["content"] == [{"toolResult": {"toolUseId": "t1", "content": [{"text": "3"}]}}]
    assert result.context_wrapper.usage.total_tokens == 136


# ------------------------------------------------------------------ boto3 client (no network)

class _Raw:
    def __init__(self, body: bytes):
        self._body = body

    def stream(self, **_kwargs):
        yield self._body


def test_boto3_client_sends_bearer_token_without_aws_signature(tmp_path):
    pytest.importorskip("boto3")
    from botocore.awsrequest import AWSResponse

    config = make_config(tmp_path)
    post = FakePost()
    client = bedrock.build_bedrock_client(config, ENV, post=post)
    assert isinstance(client, bedrock.BedrockChatClient) and client.base_url == genai.BEDROCK_URLS["preprod"]
    sent = []
    body = json.dumps({"output": {"message": {"role": "assistant", "content": [{"text": "OK"}]}},
                       "stopReason": "end_turn", "usage": {"inputTokens": 3, "outputTokens": 1, "totalTokens": 4},
                       "metrics": {"latencyMs": 1}}).encode()

    def capture(request, **_kwargs):
        sent.append(request)
        return AWSResponse(request.url, 200, {"Content-Type": "application/json"}, _Raw(body))

    client.converse.__self__.meta.events.register("before-send.bedrock-runtime.*", capture)
    answer = asyncio.run(client.chat.completions.create(model="us.anthropic.claude-opus-4-6-v1", max_tokens=16,
                                                        messages=[{"role": "user", "content": "Reply OK"}]))
    assert answer.choices[0].message.content == "OK"
    [request] = sent
    assert request.url.startswith(genai.BEDROCK_URLS["preprod"] + "/model/")
    assert request.headers["Authorization"] == b"Bearer tok-1" or request.headers["Authorization"] == "Bearer tok-1"
    assert "X-Amz-Date" not in request.headers  # no AWS SigV4
    assert post.calls[0][0] == genai.TOKEN_URLS["preprod"] and len(post.calls) == 1


def test_runtime_builds_chat_model_for_bedrock(tmp_path):
    pytest.importorskip("boto3")
    config = make_config(tmp_path)
    model = build_model(config, build_client(config, env=ENV))
    assert isinstance(model.inner, OpenAIChatCompletionsModel)  # CR-20 wrapper
    with pytest.raises(RuntimeSetupError, match="GENAI_CLIENT_ID, GENAI_CLIENT_SECRET not found"):
        build_client(config, env={})
    (tmp_path / "key.pem").unlink()
    with pytest.raises(RuntimeSetupError, match="genai.key_file: file not found"):
        build_client(config, env=ENV)


# ------------------------------------------------------------------ Guardian

def test_bearer_auth_adds_token():
    httpx = pytest.importorskip("httpx")
    token = genai.PingFedToken("https://idfed/x", genai.GenAISecrets("id", SECRET, None), "s", post=FakePost())
    seen = []

    def handler(request):
        seen.append(request.headers["Authorization"])
        return httpx.Response(200, json={})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), auth=genai.bearer_auth(token)) as c:
            await c.get("https://guardian.example/x")
            await c.get("https://guardian.example/y")
    asyncio.run(run())
    with httpx.Client(transport=httpx.MockTransport(handler), auth=genai.bearer_auth(token)) as c:
        c.get("https://guardian.example/z")
    assert seen == ["Bearer tok-1"] * 3 and token.fetches == 1


@pytest.fixture
def real_cert(tmp_path):
    if shutil.which("openssl") is None:
        pytest.skip("openssl not found")
    # The system openssl with the system libraries: an inherited LD_LIBRARY_PATH (ANSA/Ansys lib64 on Linux)
    # can load another libssl, and openssl then stops with "undefined symbol" (exit 127).
    env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "LD_PRELOAD")}
    made = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=champion-test",
                           "-days", "1", "-keyout", str(tmp_path / "key.pem"), "-out", str(tmp_path / "cert.pem")],
                          capture_output=True, text=True, env=env)
    if made.returncode != 0:
        pytest.skip(f"openssl could not make a test certificate (exit {made.returncode}): {made.stderr.strip()[:300]}")
    return tmp_path


def test_guardian_client(real_cert):
    from openai import AsyncAzureOpenAI

    config = make_config(real_cert, "guardian", certs=False,
                         genai_yaml="  environment: preprod\n  cert_file: cert.pem\n  key_file: key.pem\n")
    client = build_client(config, env=ENV)
    assert isinstance(client, AsyncAzureOpenAI) and client.api_key == "apikey-" + SECRET
    assert str(client.base_url).startswith("https://eu.preprod.guardian.np.stla-azu.net/openai")
    assert isinstance(build_model(config, client).inner, OpenAIChatCompletionsModel)  # CR-20 wrapper


# ------------------------------------------------------------------ doctor

def test_doctor_lines(tmp_path):
    config = make_config(tmp_path, "guardian")
    results = {r.name: r for r in doctor.check_api_key(config, env={"GENAI_CLIENT_ID": "a",
                                                                    "GENAI_CLIENT_SECRET": SECRET})}
    assert results["GenAI secret GENAI_CLIENT_SECRET"].status == doctor.OK
    assert results["GenAI secret GENAI_API_KEY"].status == doctor.FAIL
    assert results["genai.cert_file"].status == doctor.OK
    assert all(SECRET not in r.detail for r in results.values())
    lines = {r.name: r.detail for r in doctor.check_config(config)}
    assert lines["GenAI platform"].startswith("guardian preprod")


def test_doctor_online_uses_the_genai_client(tmp_path, monkeypatch):
    config = make_config(tmp_path)

    def converse(**request):
        if request["modelId"] == "bad":
            raise RuntimeError("boom " + SECRET)
        content = [{"toolUse": {"toolUseId": "t", "name": "ping", "input": {"text": "ok"}}}] if "toolConfig" in request \
            else [{"text": "OK"}]
        return {"output": {"message": {"content": content}}, "stopReason": "end_turn"}

    monkeypatch.setattr(doctor, "_genai_client", lambda config, env: bedrock.BedrockChatClient(converse, base_url="u"))
    monkeypatch.setattr(doctor, "models_to_check", lambda config: ["good", "bad"])
    online = doctor.check_online(config, env=ENV)
    assert [r.status for r in online] == [doctor.OK, doctor.FAIL]
    assert online[1].detail == "RuntimeError" and "bedrock preprod" in online[0].detail
    tools = doctor.check_tool_calls(config, env=ENV)
    assert [r.status for r in tools] == [doctor.OK, doctor.FAIL] and "tool call returned" in tools[0].detail


def test_doctor_online_reports_setup_error(tmp_path):
    config = make_config(tmp_path)
    [result] = doctor.check_online(config, env={})
    assert result.status == doctor.FAIL and "GENAI_CLIENT_ID" in result.detail
