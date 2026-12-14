# CR-25 Embedding models shipped with the installation (10 Dec 2026)

User request: a shared installation must find its embedding model in its own folder, not in each user's
Hugging Face cache.

* `knowledge.models_dir` (default `models`, resolved against the installation folder - the folder that holds
  `config/`): `<models_dir>/<name>` or `<models_dir>/<org>/<name>`, a sentence-transformers folder with
  config.json (e.g. `models/bge-small-en-v1.5` for BAAI/bge-small-en-v1.5). Found there, Champion loads it from
  that folder, offline (`local_files_only`); otherwise the Hugging Face cache by name, as before.
* `champion kb status` / doctor: "Embedding ... OK in <folder>"; a missing model says where to put it.
* `/models/` is git-ignored: the weights are not committed; whoever installs copies the folder there.
* Tests `tests/test_cr25_local_models.py` (4); on the old code they cannot import (checked).

## CR-25.1 (Linux 11 Dec 2026)
The Linux suite (sentence-transformers installed) failed test_knowledge::test_missing_model_gives_clear_error:
CR-25 had changed the message to "not in knowledge.models_dir or the local Hugging Face cache". It now says "is
not in knowledge.models_dir and not in the local Hugging Face cache" (the known phrase kept). Serverless could not
see it: there the test matches "sentence-transformers" (package not installed). New test
`test_a_missing_model_keeps_the_known_message` uses a stand-in package, so it runs everywhere; it fails on
7a5d0e7 (checked).
