# M3b: script reviewer (2 Dec 2026)

`champion/execution/review.py`. Before the approval prompt of a script run (M3a), a reviewer agent
(`script_reviewer`; model `agents.script_reviewer.model_id`, else `llm.model_id`) gets the user's request
word for word, the static-check findings and the script. It has no tools and runs nothing. It answers
with one JSON object, parsed by Champion (plain text, works with every model and gateway):
`{"decision": "allow"|"deny", "intent_matches": true|false, "reasons": [...]}`.

* Fail closed: a model error, an answer that is not that object, `deny`, or `intent_matches: false`
  refuse the run before any prompt; the reasons are returned; nothing is run.
* `allow`: the reasons are shown in the approval prompt; the user still decides.
* Order: static check (errors refuse with no model call) -> reviewer -> approval -> re-hash -> run.
* Records: one JSON file per (script SHA-256, request, rules version) in
  `execution.scripts.reviews_folder` (`~/.champion/reviews`); the same code for the same request is
  not reviewed again (the prompt says "earlier review of this code and request"). Failed reviews and
  unreadable answers are not recorded.
* Tracing off like every Champion run (`llm.tracing`), no sensitive data in traces.
* Config: `execution.scripts.review: true` (default), `reviews_folder`. Tracks pass
  `scripts.default_reviewer` to `make_script_tool`.

Tests `tests/test_m3b_review.py` (9): allow with reasons in the prompt, record reused, another request
reviewed again; deny / intent mismatch / non-JSON / wrong value refuse with no prompt; a failed call
refuses and is not recorded; static errors stop before the reviewer; at most five reasons and the
switch; config and the reviewer's model name. Mutations B1-B6 caught. Serverless main suite 652 passed.
Linux check pending: with a real model (`atlas/...`), the reviewer must answer with the JSON object.
