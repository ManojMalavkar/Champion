# CR-23.2 Safe input paths (9 Dec 2026, T1.5a step 2)

* `policy/scope.resolve_input(level, wd, path, max_bytes=None, folders=False)`: `check_path` read (rights, ended
  grants, sensitive files, no link in the chain), then the file exists, its real path is the checked path, it is
  a regular file (a folder only when allowed), size within the limit. Used by CR-23.4 input binding.
* `execution/scripts.literal_paths` / `literal_path_findings` (T1.4j moved from pydyna/dpf_run.py): absolute
  string paths in any script must be readable; an error finding refuses the run before the prompt; device paths
  (/dev/null, /dev/stdout, /dev/stderr, /dev/tty, /dev/fd/*) are skipped. `dpf_run.input_paths` now calls it.

Tests: `tests/test_cr23_2_inputs.py` (13: outside, `..` traversal, link file, link folder, missing, folder, fifo,
size, ended grant, literal paths found, a script tool refuses before the prompt, devices allowed). With the
shared literal check removed 1 fails (checked).
