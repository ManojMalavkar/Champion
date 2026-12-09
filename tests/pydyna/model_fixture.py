"""T1.5a-M0: a small deck tree with known content (materials, includes, a missing and an unauthorized include)."""

from pathlib import Path

from champion.policy.access import make


def build(tmp: Path):
    model, secret, work = tmp / "model", tmp / "restricted", tmp / "work"
    for d in (model / "sub", model / "lib", secret, work):
        d.mkdir(parents=True, exist_ok=True)
    (secret / "hidden.k").write_text("*KEYWORD\n*MAT_ELASTIC\n6,7.8e-9,2.1e5,0.3\n*END\n")
    (model / "main.k").write_text(
        "*KEYWORD\n$ root deck\n*INCLUDE_PATH_RELATIVE\nlib\n*INCLUDE\nsub/mats.k\n*INCLUDE\nparts.k\n"
        "*INCLUDE\nmissing_file.k\n*INCLUDE\n" + str(secret / "hidden.k") + "\n"
        "*INCLUDE_TRANSFORM\nlib_part.k\n$ transform cards follow\n1,0,0,0\n"
        "*INCLUDE\nsub/lo +\nng.k\n"
        "*MAT_ELASTIC\n$      mid        ro         e        pr\n         1   7.85e-9  210000.0       0.3\n*END\n")
    (model / "sub" / "mats.k").write_text(
        "*KEYWORD\n*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE\nsteel DP600\n2,7.85e-9,210000.,0.3,350.\n"
        "*INCLUDE\nmore_mats.k\n*MAT_RIGID\n3,7.85e-9,210000.,0.3\n*END\n")
    (model / "sub" / "more_mats.k").write_text(
        "*KEYWORD\n*MAT_024\n         4   7.85e-9  210000.0       0.3     300.0\n*INCLUDE\n../parts.k\n*END\n")
    (model / "sub" / "long.k").write_text("*KEYWORD\n*MAT_NULL\n7,1.0e-9\n*END\n")
    (model / "parts.k").write_text("*KEYWORD\n*PART\nbody\n1,1,2\n*END\n")
    (model / "lib" / "lib_part.k").write_text("*KEYWORD\n*MAT_ELASTIC\n5,2.7e-9,70000.,0.33\n*END\n")
    level = make("edit", "none").with_folder(model.resolve(), "read")
    expected = {  # material id -> (keyword, file relative to model/)
        1: ("*MAT_ELASTIC", "main.k"), 2: ("*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE", "sub/mats.k"),
        3: ("*MAT_RIGID", "sub/mats.k"), 4: ("*MAT_024", "sub/more_mats.k"), 5: ("*MAT_ELASTIC", "lib/lib_part.k"),
        7: ("*MAT_NULL", "sub/long.k")}
    return model.resolve(), secret.resolve(), work.resolve(), level, expected
