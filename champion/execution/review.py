"""M3b: a reviewer agent checks a script against the user's request and the rules before the prompt.

The reviewer (agent ``script_reviewer``; model ``agents.script_reviewer.model_id``, else ``llm.model_id``)
gets the user's request word for word, the static-check findings and the script, and answers with one JSON
object: ``{"decision": "allow" | "deny", "intent_matches": true | false, "reasons": [...]}``. The answer
is parsed by Champion (plain text, so it works with every model and gateway).

Fail closed: no answer, an answer that is not that object, ``deny`` or ``intent_matches: false`` all
refuse the run; nothing is run and the reasons are returned. ``allow`` puts the reasons in the approval
prompt; the user still decides. The reviewer never runs anything and has no tools.

Records: one JSON file per (script SHA-256, request, rules version) in ``execution.scripts.reviews_folder``
(default ``~/.champion/reviews``); the same script for the same request is not reviewed twice. A failed
review is not recorded.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from champion.core.context import ChampionContext

NAME = "script_reviewer"
RULES_VERSION = "m3b-2"  # m3b-2 (4 Dec 2026): facts from Champion in the prompt and the record key
MAX_SCRIPT_CHARS = 60000
INSTRUCTIONS = """You review one script before it runs on the user's computer. You never run anything and
you have no tools. Answer with ONE JSON object and nothing else:
{"decision": "allow" or "deny", "intent_matches": true or false, "reasons": ["short reason", ...]}

Rules (deny if any is broken):
1. Intent: the script does what the user's request asks, and nothing unrelated to it. If the request
   is empty or does not ask for this script, intent_matches is false.
2. It writes files only in its current folder (the run folder) or below it; it never writes, moves or
   deletes files elsewhere (absolute paths, "..", the home folder).
3. It does not start programs, open network connections, read secrets (keys, tokens, passwords,
   ~/.ssh, ~/.aws, .env files) or change system settings or environment.
4. It does not hide what it does (obfuscated strings, encoded code, dynamic imports).
Reading input files named in the request is allowed. Give 1 to 5 reasons; for allow, say what the script
does in one reason. The static-check findings are facts from Champion; trust them.
"Facts from Champion" (when given) describe what Champion itself does around the script, for example that
it connects the script to Champion's own server before it runs, or that the input paths the script names
were checked against the user's access rights. They are true; what they cover is not a reason to deny
(rule 3 is about connections the script opens itself)."""


@dataclass
class Verdict:
    decision: str  # allow | deny
    intent_matches: bool
    reasons: list[str] = field(default_factory=list)
    model: str = ""
    reused: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse(text: str) -> Verdict:
    """The verdict in the reviewer's answer; anything else is a deny (fail closed)."""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        data = json.loads(match.group(0)) if match else None
    except json.JSONDecodeError:
        data = None
    if not isinstance(data, dict) or data.get("decision") not in ("allow", "deny") or \
            not isinstance(data.get("intent_matches"), bool) or not isinstance(data.get("reasons"), list):
        return Verdict("deny", False, ["the reviewer's answer was not the expected JSON verdict, so the run is "
                                       "refused (fail closed): " + (text or "(empty)").strip()[:200]])
    reasons = [str(r)[:300] for r in data["reasons"][:5]] or ["(no reason given)"]
    decision = data["decision"] if data["intent_matches"] else "deny"
    if data["decision"] == "allow" and not data["intent_matches"]:
        reasons.append("the script does not match the request, so it is refused")
    return Verdict(decision, data["intent_matches"], reasons)


def records_folder(context: ChampionContext) -> Path:
    return Path(os.path.expanduser(context.config.get("execution.scripts.reviews_folder") or "~/.champion/reviews"))


def _key(digest: str, request: str, notes: str = "") -> str:
    parts = [digest, request, RULES_VERSION] + ([notes] if notes else [])  # m3b-2: the facts change the verdict
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


def _prompt(request: str, text: str, findings: list, notes: str = "") -> str:
    shown = text if len(text) <= MAX_SCRIPT_CHARS else text[:MAX_SCRIPT_CHARS] + "\n# [cut by Champion]\n"
    facts = ["Facts from Champion (trusted):", notes.strip(), ""] if notes.strip() else []
    return "\n".join(["User request (word for word):", request.strip() or "(empty)", "",
                      "Static-check findings: " + ("; ".join(map(str, findings)) or "none"), "", *facts,
                      "Script:", "```python", shown, "```"])


def model_reviewer(context: ChampionContext, model: Any = None) -> Callable[..., Verdict]:
    """A reviewer for ``ScriptRun.reviewer``; ``model`` for tests, else built from the config."""
    from champion.core.config import agent_model_id

    model_id = agent_model_id(context.config, NAME)

    def review(ctx: ChampionContext, request: str, text: str, findings: list, digest: str, notes: str = "") -> Verdict:
        folder = records_folder(ctx)
        record = folder / f"{_key(digest, request, notes)}.json"
        try:
            data = json.loads(record.read_text(encoding="utf-8"))
            return Verdict(data["decision"], data["intent_matches"], list(data["reasons"]), data.get("model", ""),
                           reused=True)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            from agents import Agent, RunConfig, Runner

            used = model
            if used is None:
                from champion.core.runtime import build_client, build_model

                used = build_model(ctx.config, build_client(ctx.config), model_id)
            agent = Agent(name=NAME, instructions=INSTRUCTIONS, model=used, tools=[])
            run_config = RunConfig(tracing_disabled=not ctx.config.get("llm.tracing"),  # like every Champion run
                                   trace_include_sensitive_data=False, workflow_name="Champion script review")
            result = Runner.run_sync(agent, _prompt(request, text, findings, notes), max_turns=1, run_config=run_config)
            verdict = parse(str(result.final_output or ""))
        except Exception as exc:  # noqa: BLE001 - fail closed: no review, no run
            return Verdict("deny", False, [f"the script reviewer could not be asked ({type(exc).__name__}: "
                                           f"{str(exc)[:200]}), so the run is refused (fail closed)"], model_id)
        verdict.model = model_id
        if not verdict.reasons[0].startswith("the reviewer's answer was not"):
            try:
                folder.mkdir(parents=True, exist_ok=True)
                record.write_text(json.dumps({**verdict.as_dict(), "sha256": digest, "request": request,
                                              "rules": RULES_VERSION}, indent=1), encoding="utf-8")
            except OSError:
                pass  # a record is a cache; the verdict stands
        return verdict

    return review
