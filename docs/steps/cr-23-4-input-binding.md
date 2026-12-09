# CR-23.4 Input binding (9 Dec 2026, T1.5a step 4)

* `run_script(..., inputs={name: path})`; `make_script_tool(..., with_inputs=True)` adds the tool parameter
  `inputs` (list of `name=path`); tools without it are unchanged.
* Each input: `resolve_input` (read right, ended grants, no link, real path, regular file, `files.max_model_bytes`)
  before any prompt or run folder; refused -> `Not run: an input of <script> is not allowed: ...`.
* Prompt: the inputs are in the paths and the note (`inputs (read-only): model=...`); audit arguments `inputs`;
  run.json `inputs` (path, size).
* Just before the run the file identity (device, inode, size, mtime) is checked again: a swapped file -> not run.
* The script gets `CHAMPION_INPUTS` (JSON name -> path) only when inputs are bound; config cannot pass that name
  (`CHECK_ENV_FIXED`). The OS sandbox binds only granted folders, so no read right is added.

Tests `tests/test_cr23_4_input_binding.py` (13): same script on two models, outside / traversal / link / missing
refused before the prompt, swap after approval, bad entries, config, tool schema, no variable without inputs.
With resolve_input and the identity check removed, 6 fail (checked).
