# T1.5a-M0.2 Model files: the include tree with access checks (9 Dec 2026)

`champion/specialists/pydyna/model_files.py` (trusted code): `model_tree(context, root)` lists the root deck and
every file reached by `*INCLUDE...` keywords (not `*INCLUDE_PATH*`), recursively; `*INCLUDE_PATH` and
`*INCLUDE_PATH_RELATIVE` add search folders; ` +` continues a long name; relative names are looked up in the
including file's folder, the root folder, then the include paths. Every candidate is access-checked
(`check_path`, then `resolve_input`) before Champion looks at it: status ok / missing / not authorized (never
opened) / already listed (repeat or cycle) / not a regular file; links are refused. Limits: 2000 files, 30 levels.
Agent tool `model_files(path)` (read right): the tree, and a `NOT READ: N include file(s) ...` line when files are
missing or not authorized.

Tests `tests/pydyna/test_t15a_m0_model_files.py` (4, AM1) with `tests/pydyna/model_fixture.py` (a deck tree with
nested relative includes, an include-path folder, *INCLUDE_TRANSFORM, a continued name, a repeat, a missing and an
unauthorized include). With the access checks removed, 3 fail (checked). The restricted folder is named "restricted" (not "secret", which the sensitive-name rule would block anyway).
