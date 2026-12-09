"""CR-23.3 (T1.5a, 9 Dec 2026): policy-based authorization of M3 script runs.

``decide`` is trusted code: from facts that Champion computed itself (config, tool, static check, OS sandbox
plan, reviewer verdict) it answers ``auto`` (run without a prompt) or ``ask`` (the approval prompt, as before).
No model output can make a run ``auto``: the reviewer can only stop a run (a refusal or error already ends it in
run_script, fail closed); its "allow" is one required fact, not a permission.

``auto`` needs every one of:
* ``execution.scripts.autonomous: true`` (default false) and the tool listed in
  ``execution.scripts.autonomous_tools``;
* the tool is not a DPF run (T1.5a U1/U2: the DPF server reads files outside the sandbox and DPF runs share the
  host network; DPF runs keep the prompt until DPF isolation is built and tested);
* the backend needs no network;
* a working OS sandbox for this run (bwrap planned and probed, no network, reads confined - not ``/``);
  ``execution.scripts.sandbox: none`` or an unusable bwrap -> ask (never a run without the sandbox);
* a clean static check (no error and no warning);
* a reviewer verdict "allow" for this script and request (no reviewer -> ask).
Everything else -> ``ask``. The decision and its facts go into the audit row and run.json.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

AUTO, ASK = "auto", "ask"
NEVER_AUTO_TOOLS = frozenset({"run_dpf_script"})  # U1 / U2


@dataclass(frozen=True)
class Decision:
    mode: str
    reasons: tuple[str, ...]
    facts: dict = field(default_factory=dict)

    @property
    def auto(self) -> bool:
        return self.mode == AUTO

    def as_dict(self) -> dict:
        return {"decision": self.mode, "reasons": list(self.reasons), "facts": dict(self.facts)}

    def line(self) -> str:
        if self.auto:
            return "authorization: automatic (run policy: within the granted folders, OS sandbox, clean check, " \
                   "reviewer allow)"
        return "authorization: user approval (" + "; ".join(self.reasons) + ")"


def decide(config: Any, *, tool: str, network: bool, sandbox: Any, findings: list, review: Any) -> Decision:
    """The run's authorization; ``sandbox`` is the planned ``Sandbox`` (None = no OS sandbox)."""
    enabled = config.get("execution.scripts.autonomous") is True
    listed = tool in (config.get("execution.scripts.autonomous_tools") or ())
    facts = {
        "autonomous": enabled, "tool": tool, "tool_listed": listed, "dpf": tool in NEVER_AUTO_TOOLS,
        "network": bool(network),
        "sandbox": sandbox is not None,
        "sandbox_network": bool(getattr(sandbox, "network", False)) if sandbox is not None else None,
        "sandbox_reads_confined": (sandbox is not None and "/" not in tuple(getattr(sandbox, "read", ("/",)))),
        "findings": len(findings),
        "review": getattr(review, "decision", None),
    }
    reasons = []
    if not enabled:
        reasons.append("autonomous runs are off (execution.scripts.autonomous: false)")
    if not listed:
        reasons.append(f"{tool} is not in execution.scripts.autonomous_tools")
    if facts["dpf"]:
        reasons.append("DPF runs always ask (the DPF server reads files outside the sandbox; shared network)")
    if network:
        reasons.append("the run needs the network")
    if sandbox is None:
        reasons.append("no OS sandbox for this run")
    elif facts["sandbox_network"] or not facts["sandbox_reads_confined"]:
        reasons.append("the sandbox does not confine reads and network")
    if findings:
        reasons.append(f"the static check has {len(findings)} finding(s)")
    if facts["review"] != "allow":
        reasons.append("no reviewer verdict allow" if review is None else f"reviewer: {facts['review']}")
    return Decision(ASK, tuple(reasons), facts) if reasons else Decision(AUTO, ("all conditions met",), facts)
