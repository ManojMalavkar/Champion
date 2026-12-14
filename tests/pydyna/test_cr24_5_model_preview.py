"""CR-24.5 (AM5 round 1, Linux 9 Dec 2026: the Model sub-agent read every model file into the model context): Model
sees a model only through model_preview - bounded lines and keyword counts computed by Champion in one pass - and
its filesystem_read refuses model files; the whole model is read only by its sandboxed script."""

import asyncio
import json
import time

from agents.tool_context import ToolContext
from agents.usage import Usage

from champion.specialists.pydyna import MODEL
from champion.specialists.pydyna.tools import MODEL_READ, model_preview
from test_m3_scripts import context, make


def invoke(tool, ctx, **args):
    raw = json.dumps(args)
    return asyncio.run(tool.on_invoke_tool(
        ToolContext(ctx, usage=Usage(), tool_name=tool.name, tool_call_id="t", tool_arguments=raw), raw))


def big_deck(path, nodes):
    with open(path, "w") as handle:
        handle.write("*KEYWORD\n*NODE\n")
        for i in range(1, nodes + 1):
            handle.write(f"{i:8d}{i * 0.5:16.4f}{0.0:16.4f}{0.0:16.4f}\n")
        handle.write("*PART\ndoor\n        10         1         1\n*MAT_ELASTIC\n         1   7.85e-9  210000.0\n*END\n")


def setup(tmp_path):
    config, work = make(tmp_path)
    ctx = context(config)
    models = (tmp_path / "models").resolve()
    models.mkdir()
    ctx.level = ctx.level.with_folder(models, "read")
    return ctx, models


def test_a_large_deck_gives_a_bounded_preview_with_keyword_counts(tmp_path):
    ctx, models = setup(tmp_path)
    big_deck(models / "big.k", 1_000_000)  # about 57 MB
    started = time.monotonic()
    out = invoke(model_preview, ctx, path=str(models / "big.k"))
    seconds = time.monotonic() - started
    assert len(out) < 6000 and seconds < 20
    assert "1000008 lines" in out and "*NODE 1" in out and "*PART 1" in out and "*MAT_ELASTIC 1" in out
    assert out.count("\n") < 40  # 30 lines + 4 header lines
    block = invoke(model_preview, ctx, path=str(models / "big.k"), keyword="PART", lines=3)
    assert "1000003: *PART" in block and "1000005:         10" in block and "1000006" not in block
    assert "does not occur" in invoke(model_preview, ctx, path=str(models / "big.k"), keyword="*CONTACT")
    assert invoke(model_preview, ctx, path=str(models / "big.k"), lines=500).count("\n") < 70  # capped at 60


def test_the_preview_checks_access(tmp_path):
    ctx, models = setup(tmp_path)
    secret = (tmp_path / "secret").resolve()
    secret.mkdir()
    (secret / "hidden.k").write_text("*KEYWORD\n*END\n")
    assert invoke(model_preview, ctx, path=str(secret / "hidden.k")).startswith("BLOCKED:")


def test_model_cannot_read_model_files_but_reads_its_scripts(tmp_path):
    ctx, models = setup(tmp_path)
    (models / "main.k").write_text("*KEYWORD\n*END\n")
    out = invoke(MODEL_READ, ctx, path=str(models / "main.k"))
    assert out.startswith("BLOCKED: the Model sub-agent does not read engineering model files") and "model_preview" in out
    (ctx.working_directory / "model_a.py").write_text("print(1)\n")
    assert "print(1)" in invoke(MODEL_READ, ctx, path="model_a.py")


def test_instructions_and_tools():
    names = [getattr(t, "name", "") for t in MODEL.tools]
    assert names[:2] == ["model_files", "model_preview"]
    assert "never try to read whole model files" in MODEL.instructions


def test_title_rule():  # CR-24.7: round 1's script skipped every *_TITLE material block
    assert "the keyword (with its full name, e.g.\n     *MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE) still counts" in MODEL.instructions


def test_cr24_9_identical_preview_scans_once_but_rechecks_access_and_changes(tmp_path, monkeypatch):
    import builtins
    from champion.specialists.pydyna import model_files as mf
    from champion.core.requests import begin_turn
    ctx, models = setup(tmp_path)
    file = models / "main.k"
    file.write_text("*KEYWORD\n*NODE\n1,0,0,0\n*END\n")
    opened = []
    def counted(*args, **kwargs):
        opened.append(str(args[0]))
        return builtins.open(*args, **kwargs)
    monkeypatch.setattr(mf, "open", counted, raising=False)
    begin_turn(ctx, "count nodes")
    first = invoke(model_preview, ctx, path=str(file))
    again = invoke(model_preview, ctx, path=str(file))  # CR-24.12: the earlier preview, marked as such
    assert again.endswith(first) and again.startswith("[Champion: the same preview was already given")
    assert len(opened) == 1, "identical preview re-read the entire deck"
    file.write_text("*KEYWORD\n*PART\nbody\n1,1,1\n*END\n")
    assert "*PART 1" in invoke(model_preview, ctx, path=str(file)) and len(opened) == 2
    begin_turn(ctx, "another task")
    invoke(model_preview, ctx, path=str(file))
    assert len(opened) == 3
    ctx.level = context(ctx.config).level  # original level without the models-folder grant
    assert invoke(model_preview, ctx, path=str(file)).startswith("BLOCKED:") and len(opened) == 3


def test_cr24_9_existing_script_create_returns_repair_sha_without_overwriting(tmp_path):
    import hashlib
    import pytest
    from champion.tools.edit import prepare_create
    from champion.tools.guard import ToolError
    ctx, _ = setup(tmp_path)
    script = ctx.working_directory / "model_reuse.py"
    original = b"print('keep this script')\n"
    script.write_bytes(original)
    digest = hashlib.sha256(original).hexdigest()
    with pytest.raises(ToolError) as failure:
        prepare_create(ctx, str(script), "print('replace')\n")
    assert "file_create never overwrites" in str(failure.value)
    assert "expected_sha256=" + digest in str(failure.value)
    assert script.read_bytes() == original

