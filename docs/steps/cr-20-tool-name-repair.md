# CR-20: tool names with junk after them are repaired (5 Dec 2026)

Linux 5 Dec 2026 (atlas/gpt-oss-120b, PyDyna/DPF-Post, "Search the PyDPF-Post docs for energy and write a
script"): the model called `find_dpf_operatorsริม`; the SDK stopped the specialist with ModelBehaviorError.

`champion/core/tool_names.py`: `build_model` wraps every model in `ToolNameRepair`. After each response, a
function call whose name is not one of that call's tools (or handoffs) is renamed when its leading
`[A-Za-z0-9_-]` part is a known tool and the rest is not part of a name (Thai letters, `<|channel|>...`, a
space, `.json`). Not repaired: a different name (`find_dpf_operators2`, `runner` for `run`), junk in front,
unknown tools - the SDK refuses those as before. Each repair is logged (`champion.tool_names`, WARNING) and
kept in `model.repairs`.

Also T1.3.4a: `docs_hits` shows the first text line of each hit, not the record title
(`<label> source.<path>#chunk-N`) or the `Source: <path>` line.

Tests: `tests/test_cr20_tool_names.py` (9 names; an agent runs the repaired tool; an unknown tool still fails;
build_model wraps), one more in `test_pydyna_t134_docs_search.py` (real `dpf_post_document` text). Model-class
pins in test_llm_api/test_runtime/test_cr17_genai now check the wrapper and `.inner`. Mutations N1-N3, H1
caught. Serverless 1085 passed, 7 skipped.
