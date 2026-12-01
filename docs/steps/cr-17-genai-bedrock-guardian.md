# CR-17: `llm.provider: bedrock` and `llm.provider: guardian` (Stellantis GenAI platform)

Shared core change on `main` (T7 Core), asked for by the user on 30 Nov 2026. Built 1 Dec 2026.

## Why

Champion could use `openai` (OpenAI API or an OpenAI-compatible server) and `databricks` (Unity AI
Gateway). The user also wants the Stellantis GenAI platform: AWS Bedrock (Claude and other models) and
Guardian (Azure OpenAI: gpt-4.1, gpt-5, gpt-5-mini, gpt-5.1). How to call them is shown in the GenAI
onboarding notebook `01_system_prompt_query` (Databricks workspace).

User decisions (30 Nov 2026): both providers; the environment is chosen in `config.yaml`; Bedrock through
Champion's own adapter (no LiteLLM).

## How the platform is reached (from the notebook)

* Token: PingFederate, OAuth client credentials (`client_id`, `client_secret`, scope `prd:ge1`), sent as
  `Authorization: Bearer`. Lifetime about one hour.
* mTLS: a client certificate and key (PEM) on every model request.
* Bedrock: boto3 `bedrock-runtime` with `endpoint_url` = the gateway, AWS signing switched off
  (`UNSIGNED`), the bearer header added in a `before-sign` hook, Converse API (`converse`).
* Guardian: `AzureOpenAI` with `api_version 2024-02-01`, the API key and an httpx client that carries the
  certificate and adds the bearer header.

| | preprod | prod |
| --- | --- | --- |
| Token | `https://idfed-preprod.mpsa.com/as/token.oauth2` | `https://idfed.mpsa.com/as/token.oauth2` |
| Bedrock | `https://preprod-alb.generativea-test-rh7ar84c.np.us-xf.stla-aws.net` | `https://prod-alb.bsn0028093-6wqsebak.us-xf.stla-aws.net` (the notebook's class default, not yet checked) |
| Guardian | `https://eu.preprod.guardian.np.stla-azu.net` | `https://eu.prod.guardian.stla-azu.net` |

The notebook prints the whole token in its log; Champion never does.

## Change

* `core/config.py`: `PROVIDERS` + `bedrock`, `guardian`; new section `genai`:
  `environment` (no default; `preprod` or `prod`, case and spaces ignored), `client_id_env`
  (`GENAI_CLIENT_ID`), `client_secret_env` (`GENAI_CLIENT_SECRET`), `api_key_env` (`GENAI_API_KEY`,
  Guardian only), `cert_file`, `key_file`, `ca_bundle` (paths relative to the project root, `~` allowed),
  `scope`, `token_url`, `bedrock.{endpoint_url, region, max_tokens, read_timeout_seconds}`,
  `guardian.{endpoint, region, api_version}`. With `bedrock` / `guardian` Champion refuses: no
  environment, no certificate or key, a `llm.base_url`, `llm.api: responses`, `llm.tracing: true`.
  `model_api()`: `auto` gives Chat Completions for both.
* `core/genai.py` (new): secrets from the environment or `.env` (values never returned by the doctor
  functions), `PingFedToken` (thread safe, fetched on first use, renewed 120 s before it expires; an
  error names only the HTTP status and the OAuth error code), the mTLS `ssl_context`, `bearer_auth`
  (httpx, sync and async), `build_guardian_client` (`AsyncAzureOpenAI`).
* `core/bedrock.py` (new): `BedrockChatClient`, the part of `AsyncOpenAI` the Agents SDK's
  `OpenAIChatCompletionsModel` uses (`base_url`, `chat.completions.create`). Each call becomes one
  `converse` call in a worker thread:
  * `system` -> `system`; user / assistant text -> text blocks; assistant `tool_calls` -> `toolUse`;
    `tool` messages -> `toolResult` in a user message; neighbouring messages of one role merged; the
    conversation starts with a user message ("(earlier conversation omitted)" if the history was cut);
  * tools -> `toolConfig` (`toolSpec` with the JSON schema); `tool_choice` auto / required / one tool ->
    `auto` / `any` / `tool` (CR-14 forced routing works); `none` sends no choice;
  * `max_tokens`, `temperature`, `top_p`, `stop` -> `inferenceConfig`; `genai.bedrock.max_tokens`
    (8192) when an agent sets none;
  * the answer -> `ChatCompletion` (text, `tool_calls`, `finish_reason`, usage);
  * refused with a clear error: streaming, `response_format`, images.
  `make_boto3_client` builds the client exactly as the notebook (no signature, mTLS, bearer hook).
* `core/runtime.py`: `build_client` gives the Bedrock or Guardian client; a missing secret or file stops
  Champion at start with the name of what is missing (`RuntimeSetupError`).
* `doctor.py`: "GenAI platform" line (provider, environment, URLs); one line per secret ("found in
  .env (value not shown)"); `genai.cert_file` / `genai.key_file` (FAIL if missing, WARN if the key is
  readable by others); `boto3` for Bedrock. `--online` and the tool-call check use the chat's own client
  (30 s, no retries) and show only the error type and HTTP status.
* `config/config.example.yaml`: `genai` block; `pyproject.toml`: extra `bedrock = ["boto3>=1.34"]`.

## Tests

`tests/test_cr17_genai.py`, 28 cases: config (defaults, environment required and checked, refused llm
settings, certificate required, other providers unaffected); token (one fetch, renewal inside 120 s,
no secret in errors or `repr`); secrets from `.env`; Converse mapping (messages, tool results merged,
first message user, images refused, tools and every `tool_choice`, options and `omit`, tool config kept
for history, answer -> `ChatCompletion`); an Agents SDK `Runner` run that calls a tool through
`BedrockChatClient`; the real boto3 client with the HTTP send faked (bearer header, no `X-Amz-Date`,
one token fetch); runtime model and start errors; Guardian bearer auth (sync and async) and client with
a real self-signed certificate; doctor lines and online checks.

Mutation check (each must fail a test): no bearer hook, AWS signing on, `auto` by provider only, no
early renewal, no role merge, token-server body in the error - 6 of 6 caught.
Serverless, `main` `5e5fa14` + CR-17: 624 passed (596 + 28).

## Linux check (user)

1. `pip install -e '.[bedrock]'` in the Champion venv (boto3).
2. `.env` in the project root, `chmod 600 .env`:
   `GENAI_CLIENT_ID=...`, `GENAI_CLIENT_SECRET=...`, `GENAI_API_KEY=...` (Guardian).
3. Certificate and key, for example `~/.champion/genai/` (`chmod 600` on the key).
4. `config/config.yaml`, Bedrock:
   ```yaml
   llm:
     provider: bedrock
     model_id: us.anthropic.claude-opus-4-6-v1
     base_url: null
     api: auto
   genai:
     environment: preprod
     cert_file: ~/.champion/genai/certificate-genai.pem
     key_file: ~/.champion/genai/preprod-genai-mtls.key
   ```
   Guardian: `provider: guardian`, `model_id: gpt-4.1`.
5. `champion doctor --online`: GenAI platform line, secrets found, certificate files OK,
   `Model ... Chat Completions API succeeded (bedrock preprod)` and `tool call returned`.
6. `pytest -q`: all pass. 7. A chat at level 1.1 that uses a tool (for example "list the files here").

## Status

Built 1 Dec 2026 on `main` (working tree of a fresh clone), not committed; waiting for the user's OK.
