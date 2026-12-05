# T1.3.4: docs search answered by Champion with the hits (4 Dec 2026)

Linux 4 Dec 2026 (checklist item 7): "Search the PyDPF-Post docs for section force from binout." -> DPF-Post
called search_pydpf_post (8 results, 12000 chars), then dpf_template, and answered without a single hit,
calling Champion's template list "the PyDPF-Post documentation". The first search also printed
"Loading weights: 100%|####..." into the chat.

* `docs_hits(docs, query)` (read, no approval; `champion/specialists/pydyna/tools.py`): one search of
  `pydpf_post`, `pydpf_core` or `pydyna_api`, printed as `[n] score S | source chunk C` and the first line
  of each hit (160 characters), best first, with "Champion ran the search on your words; no model chose,
  dropped or summarised the hits" and "These are search hits, not checked facts". A missing store gives the
  M1 error (build command). On the Code, DPF-Post and DPF-Core agents.
* Direct answer (CR-15, not final): "Search the PyDPF-Post docs for X" -> DPF-Post, "Search the PyDPF /
  DPF-Core docs for X" -> DPF-Core, "Search the PyDyna docs for X" (also "look up", "find", "documentation",
  "examples", "about", "on") -> Code. Champion runs docs_hits on the user's words; no model. A second task
  in the same message ("... and write a script", ", then run ...", "; explain ...") is not matched: the
  models answer as before.
* Rule for DPF-Post and DPF-Core: dpf_template is "Champion's DPF template list", never documentation; when
  asked to search the docs, show the hits used.
* `champion/knowledge/embedding.py`: before the model loads, huggingface_hub and transformers progress bars
  are off (`HF_HUB_DISABLE_PROGRESS_BARS=1`, `disable_progress_bars()`, `disable_progress_bar()`, errors only).

Tests: `tests/pydyna/test_pydyna_t134_docs_search.py` (17: five phrasings match exactly one agent; six other
messages match none; the hit list; Champion answers with 0 model calls and an audit row; no hits and a
missing store; the source rule; quiet loading, also on the load path). Two pin tests updated (tool lists,
direct answers). Mutations D1-D5 caught. Serverless track suite 1069 passed, 7 skipped.
