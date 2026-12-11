"""CR-25 (user request 10 Dec 2026): a shared installation brings its embedding model in
<project>/models/<name> (knowledge.models_dir); Champion loads it from there, offline, before the Hugging Face cache."""

import sys
import types
from pathlib import Path

import yaml

from champion.core.config import DEFAULTS, load_config, project_root
from champion.knowledge import embedding
from champion.knowledge.embedding import SentenceTransformerEmbedder, embedder_for, local_model_path, model_in_cache

MODEL = "BAAI/bge-small-en-v1.5"


def model_folder(base: Path, name="bge-small-en-v1.5") -> Path:
    folder = base / name
    folder.mkdir(parents=True)
    (folder / "config.json").write_text("{}")
    (folder / "modules.json").write_text("[]")
    return folder


def test_the_default_is_the_project_models_folder(tmp_path):
    assert DEFAULTS["knowledge"]["models_dir"] == "models"
    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "config.yaml").write_text(yaml.safe_dump({"llm": {"model_id": "m"}}))
    config = load_config(folder / "config.yaml", env={}, cwd=tmp_path)
    assert Path(config.get("knowledge.models_dir")) == tmp_path / "models"  # the installation folder (config/..)


def test_both_layouts_are_found_and_the_cache_check_says_so(tmp_path):
    plain = model_folder(tmp_path / "a")
    assert local_model_path(MODEL, tmp_path / "a") == plain and model_in_cache(MODEL, tmp_path / "a") is True
    org = model_folder(tmp_path / "b" / "BAAI")
    assert local_model_path(MODEL, tmp_path / "b") == org
    assert local_model_path(MODEL, tmp_path / "none") is None and local_model_path(MODEL, None) is None


def test_the_embedder_loads_the_local_folder_offline(tmp_path, monkeypatch):
    folder = model_folder(tmp_path / "models")
    loaded = []

    class FakeST:
        def __init__(self, name, device="cpu", local_files_only=False):
            loaded.append((name, local_files_only))

        def encode(self, texts, **kwargs):
            import numpy as np
            return np.zeros((len(texts), 3))
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=FakeST))
    monkeypatch.setattr(embedding, "_EMBEDDERS", {})
    embedder = embedder_for(MODEL, True, tmp_path / "models")
    assert isinstance(embedder, SentenceTransformerEmbedder) and embedder.path == folder
    assert embedder.embed(["x"]) == [[0.0, 0.0, 0.0]] and loaded == [(str(folder), True)]


def test_models_are_not_committed_and_the_example_documents_the_key():
    root = project_root()
    assert "/models/" in (root / ".gitignore").read_text().splitlines()
    assert "models_dir: models" in (root / "config" / "config.example.yaml").read_text()


def test_a_missing_model_keeps_the_known_message(monkeypatch):
    """Linux 11 Dec 2026: test_knowledge's check of this message failed after CR-25 (serverless skips it, no
    sentence-transformers there); the message keeps "not in the local Hugging Face cache"."""
    import pytest
    from champion.knowledge.root import KnowledgeError

    class Missing:
        def __init__(self, *args, **kwargs):
            raise OSError("not found")
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=Missing))
    with pytest.raises(KnowledgeError, match="not in the local Hugging Face cache") as info:
        SentenceTransformerEmbedder("nobody/no-such-model-xyz", offline=True).embed(["x"])
    assert "knowledge.models_dir" in str(info.value) and "models/no-such-model-xyz" in str(info.value)
