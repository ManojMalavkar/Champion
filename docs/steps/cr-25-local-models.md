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
