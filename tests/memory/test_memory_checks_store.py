"""Platform review (9 Dec 2026): the check-history store as the first multi-terminal, owner-scoped record
store - no lost rows between processes, reads never write, newer schemas refused, owner and scope applied on
both storage and retrieval, context dimensions validated."""

import json
import multiprocessing
import sqlite3

import pytest

from champion.engineering.context import ContextError, clean_context, compatible
from champion.memory.checks import CheckHistory
from champion.memory.storage import MemoryRefused


def entry(n=0):
    return {"model_root": "/m/main.k", "fingerprint": f"{n:064x}", "identity_complete": True, "identity_gaps": "",
            "script": "/w/check.py", "script_sha256": "ab" * 32, "run_folder": f"/w/runs/{n}",
            "result_sha256": None, "execution": "passed", "result_schema": "valid", "engineering": "not verified",
            "checks": [{"check_id": "c1", "description": "d", "source": "user_request", "reference": "",
                        "outcome": "passed", "findings": 0, "proposed_corrections": 0}]}


def writer(path, start, count):
    history = CheckHistory(path, timeout=30, owner="alice")
    for n in range(start, start + count):
        history.record(entry(n))


def test_concurrent_terminals_lose_no_row(tmp_path):
    path = tmp_path / "checks.sqlite3"
    workers = [multiprocessing.get_context("spawn").Process(target=writer, args=(path, i * 25, 25))
               for i in range(4)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(120)
    assert all(w.exitcode == 0 for w in workers)
    rows = CheckHistory(path, owner="alice").runs(limit=1000)
    assert len(rows) == 100 and len({r["fingerprint"] for r in rows}) == 100
    assert all(len(r["results"]) == 1 for r in rows)


def test_reads_never_create_or_write(tmp_path):
    path = tmp_path / "h" / "checks.sqlite3"
    assert CheckHistory(path).runs() == [] and not path.exists() and not path.parent.exists()
    history = CheckHistory(path, owner="alice")
    history.record(entry())
    before = (path.stat().st_mtime_ns, path.read_bytes())
    history.runs()
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before


def test_a_newer_schema_is_refused_and_left_unchanged(tmp_path):
    path = tmp_path / "checks.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 99")
    before = path.read_bytes()
    for action in (lambda h: h.record(entry()), lambda h: h.runs()):
        with pytest.raises(MemoryRefused, match="newer than this Champion"):
            action(CheckHistory(path))
    assert path.read_bytes() == before


def test_owner_scope_and_context_on_storage_and_retrieval(tmp_path):
    path = tmp_path / "checks.sqlite3"
    CheckHistory(path, owner="alice").record(entry(1), context={"solver": "LS-DYNA", "release": "R06"},
                                             implementation="pydyna.run_model_script")
    CheckHistory(path, owner="bob").record(entry(2))
    alice = CheckHistory(path, owner="alice").runs()
    assert [r["fingerprint"] for r in alice] == [entry(1)["fingerprint"]]  # bob's row is not alice's
    assert alice[0]["owner"] == "alice" and alice[0]["scope"] == "personal"
    assert json.loads(alice[0]["context"]) == {"release": "R06", "solver": "LS-DYNA"}
    assert alice[0]["capability"] == "model_check" and alice[0]["implementation"] == "pydyna.run_model_script"
    with pytest.raises(MemoryRefused, match="scope 'team' is not available"):
        CheckHistory(path).record(entry(), scope="team")
    with pytest.raises(MemoryRefused, match="unknown context dimension"):
        CheckHistory(path).record(entry(), context={"colour": "red"})
    assert len(CheckHistory(path, owner="alice").runs()) == 1  # refused writes stored nothing


def test_context_dimensions():
    assert clean_context({"solver": "LS-DYNA", "program": "", "release": None}) == {"solver": "LS-DYNA"}
    with pytest.raises(ContextError):
        clean_context({"release": True})
    assert compatible({"release": "R06"}, {"release": "R06", "variant": "V1"})
    assert not compatible({"release": "R06"}, {"release": "R07"})


def test_the_local_principal_is_not_a_bare_user_name(tmp_path):
    owner = CheckHistory(tmp_path / "checks.sqlite3").owner
    assert owner.startswith("local:") and owner.count(":") == 2  # local:<machine>:<uid>
