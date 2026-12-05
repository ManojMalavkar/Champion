# M3a: script runs on the host Python (2 Dec 2026)

`champion/execution/scripts.py`. A saved script runs only after a static check and the user's
approval of that exact code, in a new run folder, with its output and files listed.

1. Read once (UTF-8, at most 1 MiB), SHA-256 taken.
2. Static check (AST): starting programs, signalling processes, native code (ctypes, cffi), evaluating
   strings (eval, exec, compile, `__import__`, importlib), deleting files (os.remove/unlink/rmdir,
   shutil.rmtree, `.unlink()`, `.rmdir()`), network modules (socket, urllib, http, requests) and
   `getattr(x, "system")` style lookups are errors: not run, no prompt. Tools add extra checks.
3. Approval every run (class `check`): interpreter, script, SHA-256, run folder, findings.
4. Read again: another SHA-256 refuses the run. The checked bytes go into
   `<working folder>/champion_runs/<date-time>-<name>-<sha8>/`, which is the run's folder (cwd).
5. A guard (Python audit hook) runs first: no new processes, no sockets (unless the backend allows
   them), no write / delete / rename / mkdir outside the run folder; bytecode writing off; `TMPDIR`
   inside the run folder. Then the script (runpy) with the 4a executor (no shell, clean environment
   plus `execution.scripts.env`, limits, group kill).
6. `run.log` and `run.json` in the run folder; the result lists the files written with the line count
   and first lines of text files, and `Run: PASSED` / `FAILED`.

Limits: the guard does not limit reads; an audit hook is not a sandbox (the static check refuses
native code). Config `execution.scripts`: `python` (null: Champion's Python), `env`
(`[LD_LIBRARY_PATH]`), `runs_folder` (`champion_runs`), `review` (false; M3b).

For tracks: `make_script_tool(name, backend, description, extra_checks, note, reviewer)`; generic
`run_python_script` (right edit, approval always) is offered to no agent by default.

Tests `tests/test_m3_scripts.py` (19): approved run in its own folder with files and preview; static
check refusals (11 cases) with no prompt; allowed code clean; guard stops a write outside, a hidden
`os.system` and a rename out; a change after approval not run; declined and level 1.1 run nothing;
extra checks; only configured environment names; policy and config validation. Mutations A1-A6
caught. Serverless main suite 643 passed.

Linux (2 Dec 2026, venv): `tests/test_m3_scripts.py` 19 passed; full main suite 643 passed
(after `ff5298e`: the CR-17 test certificate is made by the system openssl without the inherited
`LD_LIBRARY_PATH`, whose ANSA libssl made openssl exit 127).
