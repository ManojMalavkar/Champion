"""T1.3.4: a plain docs search is answered by Champion with the hits (Linux 4 Dec 2026: DPF-Post searched,
showed no hit and called Champion's template list "the PyDPF-Post documentation")."""

import asyncio
import sys
import types

import pytest
from fake_model import FakeModel

from champion.agents import orchestrator as orch
from champion.core.config import load_config
from champion.core.runtime import ChampionRuntime
from champion.knowledge import embedding
from champion.knowledge import search as ksearch
from champion.knowledge.root import KnowledgeError
from champion.knowledge.store import Hit
from champion.specialists import pydyna as pd
from champion.specialists.pydyna import tools as pt
from champion.storage.audit import AuditLog

POST = "Search the PyDPF-Post docs for section force from binout."


@pytest.mark.parametrize("words, agent, query", [
    (POST, "pydyna_dpf_post", "section force from binout"),
    ("search the dpf-post documentation about internal energy", "pydyna_dpf_post", "internal energy"),
    ("Please search the PyDPF docs for global kinetic energy?", "pydyna_dpf_core", "global kinetic energy"),
    ("Search the DPF-Core docs for binout time steps", "pydyna_dpf_core", "binout time steps"),
    ("Look up the PyDyna API docs for shell section", "pydyna_code", "shell section"),
])
def test_a_plain_docs_search_matches_exactly_one_agent(words, agent, query):
    found = {name: pd.docs_request(name)(words) for name in pd.DOCS_AGENTS}
    assert [name for name, args in found.items() if args] == [agent]
    assert found[agent] == {"docs": pd.DOCS_AGENTS[agent], "query": query}


@pytest.mark.parametrize("words", ["Search the docs for section force", "How do I get section forces?",
                                   "Search the PyDPF-Post docs for x and write a script",
                                   "Search the PyDPF docs for energies, then run energies.py",
                                   "Search the PyDyna docs for shells; explain the best one", "Search the PyDPF-Post docs"])
def test_anything_else_is_not_a_plain_docs_search(words):
    assert [name for name in pd.DOCS_AGENTS if pd.docs_request(name)(words)] == []  # the models answer


def hits():
    return [Hit("a", "\n  class SectionForce: reads SECFORC ... " + "x" * 300, {"source_path": "src/post/secforc.py",
                "chunk": 3}, 0.2), Hit("b", "Energy example\nmore", {"source_path": "examples/energy.py"}, 0.5)]


@pytest.fixture
def quiet_store(monkeypatch):
    calls = []
    monkeypatch.setattr(pt, "check_search_paths", lambda config: None)
    monkeypatch.setattr(ksearch, "search", lambda config, agent, collection, text, n=8, filters=None:
                        calls.append((agent, collection, text, n)) or hits())
    return calls


def test_the_hits_are_listed_best_first_with_score_source_and_first_line(quiet_store):
    out = pt.docs_hits_text(None, "pydpf_post", " section force from binout ")
    assert quiet_store == [("pydyna", "pydpf_post", "section force from binout", 8)]
    lines = out.splitlines()
    assert lines[0].startswith('PyDPF-Post docs search for "section force from binout" (collection pydpf_post): 2 hit(s)')
    assert "no model chose, dropped or summarised the hits" in lines[0]
    assert lines[1].startswith("[1] score 0.800 | src/post/secforc.py chunk 3")
    assert lines[2].strip().startswith("class SectionForce") and lines[2].endswith("...") and len(lines[2]) <= 4 + 160 + 3
    assert lines[3] == "[2] score 0.500 | examples/energy.py" and lines[4] == "    Energy example"
    assert "not checked facts" in lines[-1]


@pytest.fixture
def config(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "config.yaml").write_text(
        f"llm:\n  model_id: m\nexecution:\n  working_directory: '{tmp_path / 'work'}'\n"
        "orchestration:\n  direct_answers: true\n")
    return load_config(tmp_path / "cfg" / "config.yaml", env={}, cwd=tmp_path)


def test_champion_answers_the_search_itself_without_any_model(config, quiet_store):
    models = {}
    rt = ChampionRuntime(config, model=FakeModel([]), audit=AuditLog(), level="1.1",
                         agent_factory=lambda model: orch.build_orchestrator(
                             model, [pd.PYDYNA], config, models=lambda spec, parent: models.setdefault(
                                 spec.name, FakeModel([]))))
    turn = asyncio.run(rt.ask(POST))
    assert turn.usage.requests == 0 and all(m.calls == [] for m in models.values())
    assert "[1] score 0.800 | src/post/secforc.py chunk 3" in turn.text
    row = [r for r in rt.audit.recent(5) if r["tool"] == "docs_hits"][0]
    assert row["decision"] == "allow"


def test_no_hits_and_a_missing_store_are_said(monkeypatch):
    monkeypatch.setattr(pt, "check_search_paths", lambda config: None)
    monkeypatch.setattr(ksearch, "search", lambda *a, **k: [])
    assert "0 hit(s)" in pt.docs_hits_text(None, "pydpf_core", "x") and "No hits." in pt.docs_hits_text(None, "pydpf_core", "x")

    def missing(*a, **k):
        raise KnowledgeError("pydyna/pydpf_core: no knowledge store yet; build it with champion kb build")
    monkeypatch.setattr(ksearch, "search", missing)
    with pytest.raises(pt.ToolError, match="no knowledge store"):
        pt.docs_hits_text(None, "pydpf_core", "x")
    with pytest.raises(pt.ToolError, match="docs must be one of"):
        pt.docs_hits_text(None, "manual", "x")


def test_the_dpf_agents_never_call_the_template_list_documentation():
    for spec in (pd.DPF_POST, pd.DPF_CORE):
        assert "\"Champion's DPF template list\", never as documentation" in spec.instructions
        assert "docs_hits" in [t.name for t in spec.tools]
    assert "docs_hits" in [t.name for t in pd.CODE.tools]


def test_model_loading_prints_no_progress_bars(monkeypatch):
    switched = []
    logging = types.SimpleNamespace(disable_progress_bar=lambda: switched.append("transformers"),
                                    set_verbosity_error=lambda: switched.append("errors only"))
    monkeypatch.setitem(sys.modules, "transformers", types.ModuleType("transformers"))
    monkeypatch.setitem(sys.modules, "transformers.utils", types.SimpleNamespace(logging=logging))
    monkeypatch.setitem(sys.modules, "huggingface_hub.utils",
                        types.SimpleNamespace(disable_progress_bars=lambda: switched.append("hub")))
    monkeypatch.delenv("HF_HUB_DISABLE_PROGRESS_BARS", raising=False)
    embedding._quiet_loading()
    assert switched == ["hub", "transformers", "errors only"]
    import os
    assert os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] == "1"



def test_the_embedder_is_quiet_before_it_loads_the_model(monkeypatch):
    import os
    seen = []

    class Model:
        def __init__(self, name, **kwargs):
            seen.append(os.environ.get("HF_HUB_DISABLE_PROGRESS_BARS"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=Model))
    monkeypatch.delenv("HF_HUB_DISABLE_PROGRESS_BARS", raising=False)
    embedding.SentenceTransformerEmbedder("some-model", offline=False)._load()
    assert seen == ["1"]



def test_a_hit_shows_its_first_text_line_not_the_record_title(monkeypatch):
    """T1.3.4a (Linux 5 Dec 2026): every hit showed "PyDPF-Post source.<path>#chunk-13" (the title)."""
    from champion.specialists.pydyna.records import dpf_post_document
    doc = dpf_post_document({"class": "PyDPF-Post source", "method": "src/ansys/dpf/post/mesh.py#chunk-14",
                             "source_path": "src/ansys/dpf/post/mesh.py",
                             "description": "\n  def elements(self) -> ElementList:\n more"})
    assert doc.text.splitlines()[:2] == ["PyDPF-Post source.src/ansys/dpf/post/mesh.py#chunk-14",
                                         "Source: src/ansys/dpf/post/mesh.py"]
    monkeypatch.setattr(pt, "check_search_paths", lambda config: None)
    monkeypatch.setattr(ksearch, "search", lambda *a, **k: [Hit("a", doc.text, doc.metadata, 0.7)])
    lines = pt.docs_hits_text(None, "pydpf_post", "mesh elements").splitlines()
    assert lines[2] == "    def elements(self) -> ElementList:"


@pytest.mark.parametrize("text, shown", [
    # T1.3.4b (Linux 7 Dec 2026): the first lines of real hits were cut by the chunk split
    ("PyDPF-Post source.src/m.py#chunk-12\nSource: src/m.py\n+00\n    modal frequencies of the simulation", "modal frequencies of the simulation"),
    ("PyDPF-Post source.src/m.py#chunk-11\n14e+00  7.5043e-01\nreturns the mode shapes", "returns the mode shapes"),
    ("t#chunk-1\n######\n# Get the cyclic results\nmore", "# Get the cyclic results"),
    ("t#chunk-7\nnumber\nhtml_theme = 'pydata'", "html_theme = 'pydata'"),  # one word is not enough
    (">> from ansys.dpf.post import StaticMechanicalSimulation", ">> from ansys.dpf.post import StaticMechanicalSimulation"),
    ("t#chunk-2\n+00\n######", "+00"),                                  # no line with words: the first line, as before
    ("t#chunk-3\nSource: x", ""),
])
def test_a_hit_skips_fragment_lines_and_shows_the_first_line_with_words(text, shown):
    assert pt._first_text_line(text) == shown
