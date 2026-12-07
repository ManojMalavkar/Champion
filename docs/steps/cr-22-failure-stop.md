# CR-22 Stop after two specialist failures in one turn (7 Dec 2026)

Why: on Linux (7 Dec 2026) PyDyna/DPF-Core failed twice with InternalServerError; the orchestrator went on with
its own analysis: 27 model calls, 648865 tokens, one of its two causes wrong. "Do not retry ...; tell the user"
in the error text did not stop it.

Change: `ChampionContext.specialist_failures` (cleared at the start of each turn in `runtime.ask`) collects every
"ERROR: specialist ..." result; `stop_after_decline` (tool_use_behavior of the orchestrator and of groups) ends
the turn at `SPECIALIST_FAILURE_LIMIT` = 2 with a fixed answer that lists the failures. The model is not called
again. One failure still goes back to the model (it may explain it).

Tests: `tests/test_cr22_failure_stop.py` (two failures: 2 orchestrator calls, fixed answer; one failure: the model
answers; reset per turn). With the stop disabled the main test fails (3 calls; checked).
