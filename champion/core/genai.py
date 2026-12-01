"""CR-17: auth for the Stellantis GenAI platform (Bedrock and Guardian).

Both providers use the same two things, as in the GenAI onboarding notebook ``01_system_prompt_query``:

* a PingFederate token (OAuth client credentials, scope ``genai.scope``) sent as ``Authorization: Bearer``;
  it is fetched on first use and renewed ``REFRESH_SECONDS`` before it expires. The token, the client
  secret and the API key are never printed, logged or put into an error message;
* an mTLS client certificate and key (``genai.cert_file``, ``genai.key_file``, PEM files on the user's
  machine).

Secrets come from the environment or the project ``.env`` (like ``get_openai_api_key``, without touching
``os.environ``): ``genai.client_id_env``, ``genai.client_secret_env`` and, for Guardian only,
``genai.api_key_env``. URLs per ``genai.environment`` (``preprod`` or ``prod``); each can be overridden.
"""

from __future__ import annotations

import asyncio
import ssl
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from champion.core.config import GENAI_PROVIDERS, Config, get_openai_api_key

REFRESH_SECONDS = 120

# From the onboarding notebook (30 Nov 2026). The Bedrock prod URL is the notebook's class default.
TOKEN_URLS = {
    "preprod": "https://idfed-preprod.mpsa.com/as/token.oauth2",
    "prod": "https://idfed.mpsa.com/as/token.oauth2",
}
BEDROCK_URLS = {
    "preprod": "https://preprod-alb.generativea-test-rh7ar84c.np.us-xf.stla-aws.net",
    "prod": "https://prod-alb.bsn0028093-6wqsebak.us-xf.stla-aws.net",
}
GUARDIAN_URLS = {
    "preprod": "https://{region}.preprod.guardian.np.stla-azu.net",
    "prod": "https://{region}.prod.guardian.stla-azu.net",
}


class GenAISetupError(RuntimeError):
    """A secret, a certificate file or a token is missing. The message never holds a secret."""


@dataclass(frozen=True)
class GenAISecrets:
    client_id: str
    client_secret: str
    api_key: str | None  # Guardian only

    def __repr__(self) -> str:  # never show the values
        return "GenAISecrets(<hidden>)"


def is_genai(config: Config) -> bool:
    return config.get("llm.provider") in GENAI_PROVIDERS


def secret_names(config: Config) -> list[str]:
    """Environment variable names the provider needs (Guardian also needs the API key)."""
    names = [config.get("genai.client_id_env"), config.get("genai.client_secret_env")]
    if config.get("llm.provider") == "guardian":
        names.append(config.get("genai.api_key_env"))
    return names


def find_secrets(config: Config, env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Where each needed secret was found: ``environment``, ``.env`` or ``missing`` (values not returned)."""
    return {name: get_openai_api_key(config.root, env, name)[1] for name in secret_names(config)}


def load_secrets(config: Config, env: Mapping[str, str] | None = None) -> GenAISecrets:
    values: dict[str, str] = {}
    missing = []
    for name in secret_names(config):
        value, _source = get_openai_api_key(config.root, env, name)
        if value is None:
            missing.append(name)
        else:
            values[name] = value
    if missing:
        raise GenAISetupError(f"{', '.join(missing)} not found in the environment or .env; run 'champion doctor'")
    api_key = values.get(config.get("genai.api_key_env")) if config.get("llm.provider") == "guardian" else None
    return GenAISecrets(values[config.get("genai.client_id_env")], values[config.get("genai.client_secret_env")],
                        api_key)


def cert_files(config: Config) -> tuple[Path, Path]:
    """The mTLS certificate and key; both must be existing files."""
    paths = []
    for label in ("genai.cert_file", "genai.key_file"):
        path = config.get(label)
        if not path:
            raise GenAISetupError(f"{label} is not set in config.yaml")
        if not Path(path).is_file():
            raise GenAISetupError(f"{label}: file not found: {path}")
        paths.append(Path(path))
    return paths[0], paths[1]


def token_url(config: Config) -> str:
    return config.get("genai.token_url") or TOKEN_URLS[config.get("genai.environment")]


def bedrock_url(config: Config) -> str:
    return config.get("genai.bedrock.endpoint_url") or BEDROCK_URLS[config.get("genai.environment")]


def guardian_url(config: Config) -> str:
    url = config.get("genai.guardian.endpoint") or GUARDIAN_URLS[config.get("genai.environment")]
    return url.format(region=config.get("genai.guardian.region"))


def server_verify(config: Config) -> Any:
    """``verify`` for the token server and boto3: ``genai.ca_bundle`` or the default CAs (True)."""
    return config.get("genai.ca_bundle") or True


def ssl_context(config: Config) -> ssl.SSLContext:
    """Server check with the default CAs (or ``genai.ca_bundle``), plus the mTLS client certificate."""
    cert, key = cert_files(config)
    ctx = ssl.create_default_context(cafile=config.get("genai.ca_bundle") or None)
    ctx.load_cert_chain(certfile=str(cert), keyfile=str(key))
    return ctx


class PingFedToken:
    """A PingFederate client-credentials token, shared by all model calls of one client.

    Thread safe (Bedrock calls run in worker threads). ``post`` is ``httpx.post``-like and only
    replaced in tests; ``clock`` gives seconds.
    """

    def __init__(self, url: str, secrets: GenAISecrets, scope: str, *, verify: Any = True,
                 post: Callable[..., Any] | None = None, clock: Callable[[], float] = time.time,
                 timeout: float = 30.0) -> None:
        self._url = url
        self._secrets = secrets
        self._scope = scope
        self._verify = verify
        self._post = post
        self._clock = clock
        self._timeout = timeout
        self._token: str | None = None
        self._expires = 0.0
        self._lock = threading.Lock()
        self.fetches = 0  # how many tokens were fetched (tests)

    def __repr__(self) -> str:
        return f"PingFedToken({self._url!r}, <hidden>)"

    def get(self) -> str:
        with self._lock:
            if self._token is None or self._clock() > self._expires - REFRESH_SECONDS:
                self._fetch()
            return self._token  # type: ignore[return-value]

    async def aget(self) -> str:
        return await asyncio.to_thread(self.get)

    def _fetch(self) -> None:
        post = self._post
        if post is None:
            import httpx

            post = httpx.post
        data = {"client_id": self._secrets.client_id, "client_secret": self._secrets.client_secret,
                "grant_type": "client_credentials", "scope": self._scope}
        try:
            response = post(self._url, data=data, timeout=self._timeout, verify=self._verify,
                            headers={"Content-Type": "application/x-www-form-urlencoded"})
        except Exception as exc:  # noqa: BLE001 - the type only, the message could echo the request
            raise GenAISetupError(f"GenAI token request to {self._url} failed ({type(exc).__name__})") from None
        status = getattr(response, "status_code", None)
        try:
            body = response.json()
        except Exception:  # noqa: BLE001
            body = {}
        if status != 200 or not isinstance(body, Mapping) or not body.get("access_token"):
            code = body.get("error") if isinstance(body, Mapping) and isinstance(body.get("error"), str) else ""
            detail = f", {code[:60]}" if code else ""  # the OAuth error code only (invalid_client ...)
            raise GenAISetupError(f"GenAI token request refused (HTTP {status}{detail}); check the client id, "
                                  "the client secret and genai.environment")
        try:
            lifetime = float(body.get("expires_in", 0))
        except (TypeError, ValueError):
            lifetime = 0.0
        self._token = str(body["access_token"])
        self._expires = self._clock() + max(lifetime, 0.0)
        self.fetches += 1


def make_token(config: Config, env: Mapping[str, str] | None = None, *,
               post: Callable[..., Any] | None = None, secrets: GenAISecrets | None = None) -> PingFedToken:
    secrets = secrets or load_secrets(config, env)
    return PingFedToken(token_url(config), secrets, config.get("genai.scope"), verify=server_verify(config),
                        post=post)


def bearer_auth(token: PingFedToken):
    """httpx auth that puts ``Authorization: Bearer <token>`` on every request (Guardian)."""
    import httpx

    class BearerAuth(httpx.Auth):
        def sync_auth_flow(self, request):
            request.headers["Authorization"] = f"Bearer {token.get()}"
            yield request

        async def async_auth_flow(self, request):
            request.headers["Authorization"] = f"Bearer {await token.aget()}"
            yield request

    return BearerAuth()


def build_guardian_client(config: Config, env: Mapping[str, str] | None = None, *, sync: bool = False,
                          timeout: float | None = None, max_retries: int | None = None,
                          post: Callable[..., Any] | None = None):
    """``AsyncAzureOpenAI`` (``AzureOpenAI`` with ``sync``, for the doctor) for Guardian:
    API key + bearer token + mTLS client certificate. The model ID is the deployment name."""
    import httpx
    from openai import AsyncAzureOpenAI, AzureOpenAI

    secrets = load_secrets(config, env)
    token = make_token(config, env, post=post, secrets=secrets)
    ctx = ssl_context(config)
    kwargs: dict[str, Any] = {"api_version": config.get("genai.guardian.api_version"),
                              "azure_endpoint": guardian_url(config), "api_key": secrets.api_key}
    if timeout is not None:
        kwargs["timeout"] = timeout
    if max_retries is not None:
        kwargs["max_retries"] = max_retries
    if sync:
        return AzureOpenAI(http_client=httpx.Client(verify=ctx, auth=bearer_auth(token)), **kwargs)
    return AsyncAzureOpenAI(http_client=httpx.AsyncClient(verify=ctx, auth=bearer_auth(token)), **kwargs)
