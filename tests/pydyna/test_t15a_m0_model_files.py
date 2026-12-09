"""T1.5a-M0.2 (AM1): the include tree of a deck with the access checked for every file."""

from types import SimpleNamespace

from champion.policy.scope import PolicyDenied
from champion.specialists.pydyna.model_files import DENIED, MISSING, OK, REPEATED, describe, model_tree
from model_fixture import build

import pytest


def ctx(level, work):
    return SimpleNamespace(level=level, working_directory=work,
                           config=SimpleNamespace(get=lambda k, d=None: 8 * 2**30 if k == "files.max_model_bytes" else d))


def test_the_tree_lists_every_file_with_its_status(tmp_path):
    model, secret, work, level, _ = build(tmp_path)
    files = model_tree(ctx(level, work), str(model / "main.k"))
    status = {f.path if f.status == OK or f.status == REPEATED else f.name: f.status for f in files}
    assert status[str(model / "main.k")] == OK
    for rel in ("sub/mats.k", "sub/more_mats.k", "parts.k", "lib/lib_part.k", "sub/long.k"):
        assert str(model / rel) in status, rel
    assert status["missing_file.k"] == MISSING
    assert status[str(secret / "hidden.k")] == DENIED
    repeated = [f for f in files if f.status == REPEATED]
    assert len(repeated) == 1 and repeated[0].included_by == str(model / "sub" / "more_mats.k")
    nested = next(f for f in files if f.path == str(model / "sub" / "more_mats.k"))
    assert nested.depth == 2 and nested.included_by == str(model / "sub" / "mats.k")
    transform = next(f for f in files if f.path == str(model / "lib" / "lib_part.k"))
    assert transform.keyword == "*INCLUDE_TRANSFORM"
    text = describe(files)
    assert "NOT READ: 2 include file(s)" in text and "[not authorized]" in text and "[missing]" in text


def test_an_unauthorized_include_is_never_opened(tmp_path, monkeypatch):
    model, secret, work, level, _ = build(tmp_path)
    opened = []
    import builtins
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: opened.append(str(p)) or real_open(p, *a, **k))
    model_tree(ctx(level, work), str(model / "main.k"))
    assert str(secret / "hidden.k") not in opened


def test_the_root_must_be_readable(tmp_path):
    model, secret, work, level, _ = build(tmp_path)
    with pytest.raises(PolicyDenied):
        model_tree(ctx(level, work), str(secret / "hidden.k"))


def test_a_link_include_is_not_followed(tmp_path):
    import os
    model, secret, work, level, _ = build(tmp_path)
    os.symlink(secret / "hidden.k", model / "link.k")
    (model / "root2.k").write_text("*KEYWORD\n*INCLUDE\nlink.k\n*END\n")
    files = model_tree(ctx(level, work), str(model / "root2.k"))
    assert files[1].status in (DENIED, MISSING) and "link" in files[1].reason
