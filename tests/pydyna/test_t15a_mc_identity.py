"""T1.5a-MC3: model identity - content fingerprint of the include tree; complete only when every file was read;
an incomplete identity is said so and never blocks the check (D-MC8)."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

from champion.policy.access import make
from champion.specialists.pydyna.model_files import OK, ModelFile, model_identity, model_tree
from test_m3_scripts import runs
from test_t15a_m0_model_run import call, setup


class Config(dict):
    def get(self, key, default=None):
        return {"files.max_model_bytes": 1 << 30}.get(key, default)


def clean_model(folder: Path) -> Path:
    (folder / "inc").mkdir(parents=True)
    (folder / "main.k").write_text("*KEYWORD\n*INCLUDE\ninc/parts.k\n*END\n")
    (folder / "inc" / "parts.k").write_text("*KEYWORD\n*PART\nbody\n1,1,1\n*END\n")
    return folder / "main.k"


def identity_of(tmp_path: Path, root: Path) -> dict:
    ctx = SimpleNamespace(level=make("read", "none").with_folder(tmp_path.resolve(), "read"),
                          working_directory=tmp_path.resolve(), config=Config())
    return model_identity(model_tree(ctx, str(root)))


def test_same_content_same_fingerprint_one_byte_new_fingerprint(tmp_path):
    first = identity_of(tmp_path, clean_model(tmp_path / "a"))
    assert first["complete"] and first["incomplete"] == [] and len(first["files"]) == 2
    assert {f["relative"] for f in first["files"]} == {"main.k", "inc/parts.k"}
    shutil.copytree(tmp_path / "a", tmp_path / "copy")
    assert identity_of(tmp_path, tmp_path / "copy" / "main.k")["fingerprint"] == first["fingerprint"]
    parts = tmp_path / "copy" / "inc" / "parts.k"
    parts.write_text(parts.read_text().replace("1,1,1", "1,1,2"))
    assert identity_of(tmp_path, tmp_path / "copy" / "main.k")["fingerprint"] != first["fingerprint"]


def test_a_missing_include_makes_it_incomplete_with_the_reason(tmp_path):
    root = clean_model(tmp_path / "m")
    root.write_text("*KEYWORD\n*INCLUDE\ninc/parts.k\n*INCLUDE\ngone.k\n*END\n")
    identity = identity_of(tmp_path, root)
    assert not identity["complete"] and identity["fingerprint"] and identity["incomplete"] == ["gone.k: missing"]


def test_a_file_that_cannot_be_hashed_does_not_raise(tmp_path):
    root = clean_model(tmp_path / "m")
    files = [ModelFile(str(root), OK, "", 0, "main.k", "", 0),
             ModelFile(str(tmp_path / "m" / "vanished.k"), OK, str(root), 2, "vanished.k", "*INCLUDE", 1)]
    identity = model_identity(files)
    assert not identity["complete"] and identity["incomplete"][0].startswith("vanished.k: not hashed")


def test_the_run_shows_the_identity_and_keeps_it_in_run_json(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)          # the M0 fixture: a missing and an unauthorized include
    out = call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    assert "Run: PASSED" in out                     # an incomplete identity never blocks the check
    assert "Model identity (Champion): fingerprint " in out and "INCOMPLETE - it covers the 6 file(s) read" in out
    assert "missing_file.k: missing" in out and "not authorized" in out
    record = json.loads((runs(work)[-1] / "run.json").read_text())
    identity = record["input_facts"]["model_identity"]
    assert identity["complete"] is False and len(identity["fingerprint"]) == 64 and len(identity["files"]) == 6
    tree = json.loads((runs(work)[-1] / "model_files.json").read_text())
    assert tree["identity"]["fingerprint"] == identity["fingerprint"]
