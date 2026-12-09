# CR-23.3 Run policy (9 Dec 2026, T1.5a step 3)

`execution/run_policy.decide` (trusted code, no model) answers `auto` or `ask` for every M3 run, just before the
approval prompt. `auto` needs all of: `execution.scripts.autonomous: true` (default **false**); the tool in
`execution.scripts.autonomous_tools` (default run_pydyna_script, run_model_script); not `run_dpf_script` (U1/U2,
hard-coded); no network; an OS sandbox planned and probed for this run with no network and confined reads
(`sandbox: none`, an unusable bwrap or `outside` access -> ask; an unusable bwrap still refuses the run before
any prompt, as in M3e); a clean static check (no error, no warning); reviewer verdict allow (no reviewer -> ask).
A reviewer refusal or error still ends the run before any prompt (M3b, fail closed). Anything else -> the prompt,
unchanged. Without an approver an `ask` run is refused (unchanged).

Recorded: `authorization` (decision, reasons, facts) in the audit arguments of the tool row and in run.json; the
result has the line `authorization: automatic (...)` or `authorization: user approval (reasons)`.
`champion doctor`: one line "Script runs" (approval for every run / autonomous for <tools>, DPF runs ask / WARN
when autonomous is on but the sandbox is none or not usable). Not the wider Champion Doctor v2.

Tests `tests/test_cr23_3_run_policy.py` (20); config/config.example.yaml documents both keys (fix 2, the example test caught them missing in the first commit). The automatic path is tested with a sandbox test double (decision
path only); real bwrap enforcement stays covered by the M3e tests on Linux. With a policy that always says auto,
14 fail (checked). Autonomy is not enabled in any user configuration.
