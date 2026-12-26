"""T1.5a-MC-W P5 (F5): library_search prefers an ACCEPTED, still compatible version, then the newest reusable
one; older versions are marked outdated and versions that cannot be reused now say why - never silently first."""

import hashlib
import time

from champion.specialists.pydyna import library as lib
from champion.specialists.commands import run_command
from champion.specialists.pydyna import LIBRARY_COMMANDS
from test_t15a_m0_model_run import call, setup

ACCEPT, _ = LIBRARY_COMMANDS


def two_versions(tmp_path):
    ctx, work, model, *_ = setup(tmp_path)
    assert "Run: PASSED" in call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    old = hashlib.sha256((work / "extract_materials.py").read_bytes()).hexdigest()
    time.sleep(1.1)  # created has second resolution
    (work / "extract_materials.py").write_text((work / "extract_materials.py").read_text() + "# v2\n")
    assert "Run: PASSED" in call(ctx, "extract_materials.py", [f"model={model / 'main.k'}"])
    new = hashlib.sha256((work / "extract_materials.py").read_bytes()).hexdigest()
    return ctx, old, new


def first_match(text):
    return next(line for line in text.splitlines() if line.startswith("- "))


def test_newest_reusable_version_comes_first_and_older_is_marked_outdated(tmp_path):
    ctx, old, new = two_versions(tmp_path)
    found = lib.search_text(ctx, "extract all materials")
    assert f"extract_materials {new[:8]}" in first_match(found) and "RECOMMENDED" in first_match(found), found
    assert f"OUTDATED: newer version {new[:8]}" in found


def test_an_accepted_compatible_version_is_preferred(tmp_path):
    ctx, old, new = two_versions(tmp_path)
    run_command(ACCEPT, ctx, f"extract_materials {old[:8]} checked")
    found = lib.search_text(ctx, "extract all materials")
    assert f"extract_materials {old[:8]}" in first_match(found) and "ACCEPTED" in first_match(found), found


def test_a_version_that_cannot_be_reused_says_why(tmp_path, monkeypatch):
    ctx, old, new = two_versions(tmp_path)
    real = lib.installed_versions
    monkeypatch.setattr(lib, "installed_versions", lambda names=lib.TRACKED_PACKAGES: {
        **real(names), "python": "2.7.0", **{n: "0.0.0" for n in names if n != "python"}})
    found = lib.search_text(ctx, "extract all materials")
    assert "NOT REUSABLE" in first_match(found) or "NOT REUSABLE" in found, found
    assert "RECOMMENDED" not in found
