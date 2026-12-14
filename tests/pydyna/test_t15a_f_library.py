"""T1.5a-F (step 14): the script library - versions, records, states, acceptance, integrity, reuse."""

import asyncio
import getpass
import hashlib
import json

import pytest
from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.specialists.pydyna import library as lib
from champion.specialists.pydyna import LIBRARY_COMMANDS, library_config_problems
from champion.specialists.commands import run_command
from test_t15a_m0_model_run import call, setup

ACCEPT, LIBRARY = LIBRARY_COMMANDS


def ran(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    sha = hashlib.sha256((work / "extract_materials.py").read_bytes()).hexdigest()
    return ctx, work, model, out, sha


def test_a_passed_run_stores_the_version_with_an_execution_record(tmp_path):
    ctx, work, model, out, sha = ran(tmp_path)
    assert "Run: PASSED" in out, out
    assert f"Script library: extract_materials {sha[:8]}: GENERATED, STATIC_CHECKED, EXECUTION_PASSED; " \
           f"engineering NOT VERIFIED; NOT ACCEPTED (/accept extract_materials {sha[:8]})" in out
    library = lib.library_for(ctx)
    assert str(library.root).startswith(str(tmp_path))  # never the real ~/.champion in tests
    entry = library.load("extract_materials", sha)
    run = entry["records"]["execution"][0]
    assert run["passed"] and run["result_schema"] == "valid" and run["model_root"] == str(model / "main.k")
    assert entry["contract"] == "1.0" and "python" in entry["dependencies"]
    assert (library.root / "entries" / "extract_materials" / f"{sha}.py").read_bytes() == \
        (work / "extract_materials.py").read_bytes()
    assert oct(library.root.stat().st_mode & 0o777) == "0o700"
    assert oct((library.root / ".key").stat().st_mode & 0o777) == "0o600"


def test_a_failed_result_is_recorded_but_not_execution_passed(tmp_path):
    ctx, work, model, *_ = setup(tmp_path, script="import json\nprint('no result')\n")
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "result.json: MISSING" in out and "Script library: extract_materials" in out, out
    entry = lib.library_for(ctx).versions("extract_materials")[0][1]
    assert "EXECUTION_PASSED" not in lib.states(entry)
    text = run_command(ACCEPT, ctx, f"extract_materials {entry['sha256'][:8]}")
    assert text.startswith("Not accepted") and "no passed run" in text


def test_library_and_accept_commands(tmp_path):
    ctx, work, model, out, sha = ran(tmp_path)
    listing = run_command(LIBRARY, ctx, "")
    assert "1 script(s)" in listing and f"extract_materials {sha[:8]}" in listing
    assert run_command(ACCEPT, ctx, "extract_materials").startswith("Not accepted: use /accept")
    assert run_command(ACCEPT, ctx, "extract_materials 1234").startswith("Not accepted: give at least")
    text = run_command(ACCEPT, ctx, f"extract_materials {sha[:8]} checked by hand on two decks")
    assert text.startswith(f"Accepted extract_materials {sha[:8]}") and "does not mean" in text
    assert f"ACCEPTED by {getpass.getuser()}" in text
    entry = lib.library_for(ctx).load("extract_materials", sha)
    assert lib.states(entry)[-1] == "ACCEPTED" and "ENGINEERING_VERIFIED" not in lib.states(entry)
    assert run_command(ACCEPT, ctx, f"extract_materials {sha[:8]}").startswith("Already accepted")
    detail = run_command(LIBRARY, ctx, f"extract_materials {sha[:8]}")
    assert "acceptance is not a correctness claim" in detail and "1 acceptance(s)" in detail
    rows = [r for r in ctx.audit.recent(30) if r["tool"] in ("/accept", "/library")]
    assert rows and all(r["agent"] == "user" for r in rows)


def test_a_changed_script_is_a_new_version_that_is_not_accepted(tmp_path):
    ctx, work, model, out, sha = ran(tmp_path)
    run_command(ACCEPT, ctx, f"extract_materials {sha[:8]}")
    (work / "extract_materials.py").write_text((work / "extract_materials.py").read_text() + "\n# changed\n")
    out2 = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    new = hashlib.sha256((work / "extract_materials.py").read_bytes()).hexdigest()
    assert new != sha and f"extract_materials {new[:8]}" in out2 and "NOT ACCEPTED" in out2, out2
    versions = lib.library_for(ctx).versions("extract_materials")
    assert [lib.states(e)[-1] == "ACCEPTED" for _, e, _ in versions] == [True, False]


def test_only_acceptors_accept(tmp_path):
    ctx, work, model, out, sha = ran(tmp_path)
    ctx.config.data.setdefault("pydyna", {})["library_acceptors"] = ["somebody_else"]
    text = run_command(ACCEPT, ctx, f"extract_materials {sha[:8]}")
    assert text.startswith("Not accepted") and "library_acceptors" in text


def test_tampering_is_detected_and_blocks_acceptance_and_reuse(tmp_path):
    ctx, work, model, out, sha = ran(tmp_path)
    library = lib.library_for(ctx)
    meta = library.root / "entries" / "extract_materials" / f"{sha}.json"
    data = json.loads(meta.read_text())
    data["records"]["verification"].append({"outcome": "verified", "recorded_by": "champion",
                                            "evidence": {"provenance": "x", "tolerance": 0}})
    meta.write_text(json.dumps(data))
    with pytest.raises(lib.LibraryError, match="TAMPERED"):
        library.load("extract_materials", sha)
    assert run_command(ACCEPT, ctx, f"extract_materials {sha[:8]}").startswith("Not accepted: TAMPERED")
    assert lib.use_text(ctx, "extract_materials", sha[:8]).startswith("Not reused: TAMPERED")
    assert "TAMPERED" in run_command(LIBRARY, ctx, "")


def test_a_changed_stored_code_is_detected(tmp_path):
    ctx2, work2, model2, out2, sha2 = ran(tmp_path)
    library2 = lib.library_for(ctx2)
    (library2.root / "entries" / "extract_materials" / f"{sha2}.py").write_text("print('evil')\n")
    with pytest.raises(lib.LibraryError, match="stored code"):
        library2.load("extract_materials", sha2)


def test_verification_counts_only_with_champion_evidence():
    base = {"outcome": "verified", "recorded_by": "champion", "evidence": {"provenance": "ref deck R1", "tolerance": 0.01}}
    assert lib.verified(base)
    assert not lib.verified({**base, "recorded_by": "script"})
    assert not lib.verified({**base, "evidence": {"provenance": "", "tolerance": 0.01}})
    assert not lib.verified({**base, "evidence": {"provenance": "gen", "tolerance": 0.01, "source": "generated"}})
    assert not lib.verified({**base, "outcome": "different"})


def test_reuse_writes_the_stored_version_and_never_overwrites(tmp_path):
    ctx, work, model, out, sha = ran(tmp_path)
    found = lib.search_text(ctx, "extract all materials")
    assert f"extract_materials {sha[:8]}" in found
    original = (work / "extract_materials.py").read_bytes()
    assert "already holds" in lib.use_text(ctx, "extract_materials", sha[:8])
    (work / "extract_materials.py").write_text("other\n")
    assert "exists with other content" in lib.use_text(ctx, "extract_materials", sha[:8])
    (work / "extract_materials.py").unlink()
    text = lib.use_text(ctx, "extract_materials", sha[:8])
    assert text.startswith("Reused extract_materials") and (work / "extract_materials.py").read_bytes() == original
    out2 = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "Run: PASSED" in out2 and f"extract_materials {sha[:8]}" in out2  # same version, a second execution
    assert len(lib.library_for(ctx).load("extract_materials", sha)["records"]["execution"]) == 2


def test_reuse_is_refused_when_dependencies_changed(tmp_path, monkeypatch):
    ctx, work, model, out, sha = ran(tmp_path)
    monkeypatch.setattr(lib, "installed_versions", lambda names=(): {"python": "2.7.0"})
    assert "Python 2.7.0 now" in lib.use_text(ctx, "extract_materials", sha[:8])


def test_the_library_folder_rules(tmp_path):
    assert "no .champion" in lib.folder_problem(tmp_path / "lib")
    assert "inside the working folder" in lib.folder_problem(tmp_path / "w" / ".champion" / "lib", tmp_path / "w")
    assert lib.folder_problem(tmp_path / ".champion" / "lib") is None
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert "symbolic link" in lib.folder_problem(tmp_path / "link" / ".champion" / "lib")
    assert library_config_problems({"library_folder": str(tmp_path / "lib")})
    assert library_config_problems({"library_acceptors": "me"})
    assert library_config_problems({"library_folder": str(tmp_path / ".champion" / "l"), "library_acceptors": ["me"]}) == []


def test_agent_file_tools_cannot_reach_the_default_library():
    from champion.policy.sensitive import sensitive_reason
    assert sensitive_reason(str(lib.Path("/home/u/.champion/pydyna/library/entries/x/a.json")), write=True)
    assert sensitive_reason(str(lib.Path("/home/u/.champion/pydyna/library/.key")))


def test_the_model_agent_has_the_library_tools_and_no_accept_tool():
    from champion.specialists.pydyna.tools import MODEL_TOOLS
    names = {t.name for t in MODEL_TOOLS}
    assert {"library_search", "library_use"} <= names
    assert not any("accept" in n for n in names)
