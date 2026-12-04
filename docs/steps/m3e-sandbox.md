# M3e: script runs in an OS sandbox (bubblewrap), 4 Dec 2026

Why: M3a-M3c are layers (static check, reviewer, approval, Python guard, limits, undo), not isolation; the
guard is an audit hook that compiled code can pass and it does not restrict reads.

Linux probe (lh5108px, 3 Dec 2026): /usr/bin/bwrap 0.4.0 (not setuid), user namespaces on, kernel 4.18;
writes outside a bound folder fail (read-only), no network with --unshare-net, the venv Python imports
ansys.dyna.core in a root holding only the allowed folders ($HOME and /nobackup not there).

What runs now (`champion/execution/sandbox.py`, used by `run_script` when `execution.scripts.sandbox: bwrap`,
the default):

* new user, pid, ipc, uts, cgroup namespaces; no network unless the backend needs it; new session; the
  script dies with Champion; HOME and TMPDIR in the run folder's tmp; /tmp is an empty tmpfs;
* an empty root with ONLY these folders, read-only: /usr, /etc, /bin /sbin /lib /lib64 (as on the host),
  the interpreter's folders (what it reports: prefixes and sys.path, and its symlink chain), the
  LD_LIBRARY_PATH folders, the working folder and the folders your access level grants; all of / read-only
  when the access level reads outside the working folder;
* the run folder is the only writable folder (given and real path), bound on top;
* the M3a guard and static check still run inside.

bwrap configured but not usable (not found, cannot make a sandbox): the run is refused before the reviewer
and the prompt ("Not run: ... would run in the OS sandbox ..."): never silently without it.
`execution.scripts.sandbox: none` runs without it and the approval prompt says "NO OS sandbox".
`execution.scripts.bwrap` gives its absolute path (default: bwrap on PATH). The approval prompt names the
sandbox; run.json records program, read and write folders and network.

Not covered: reads inside the allowed folders; CPU/memory beyond the rlimits (no cgroups); DPF runs
(run_dpf_script) are not yet in it (M3e.5).

Tests: tests/test_m3e_sandbox.py (10: argv and binds, outside read, nested folders, fail closed, prompt
without sandbox, a run through a fake bwrap, config values; 2 real-bwrap tests run where bwrap works).
tests/sandbox_mode.py makes the M3 tests use bwrap where it works, so on Linux the M3a/M3b tests run inside
the real sandbox. Mutations E1-E5 caught (no --unshare-net, no writable bind, fail open, not-granted folder
bound, outside read ignored). Serverless main suite 673 passed, 3 skipped (no bwrap there).

Linux acceptance (4 Dec 2026, lh5108px): all tests passed (the real-bwrap tests ran); live
"Run the PyDyna script shell_part.py": prompt "OS sandbox bwrap (no network; read-only: 12 folder(s); writable:
the run folder only)", exit 0 in 17.5 s, shell_part.k (21 lines) in the run folder, PASSED, change #1.

Linux checks (done):

    git pull
    python -m pytest -q -p no:cacheprovider tests/test_m3e_sandbox.py -rs     # 10 passed, none skipped
    python -m pytest -q -p no:cacheprovider tests/test_m3_scripts.py tests/test_m3b_review.py  # inside bwrap

4 Dec 2026 (Linux, DPF run in bwrap PASSED up to the script's own plot error): matplotlib built its font cache
in HOME (the run's tmp) and it was listed and previewed as a result (5250 lines). Now HOME = TMPDIR = the run
folder's tmp with and without the sandbox (run_steps(home=...); before, without the sandbox HOME was a temp
folder outside the run folder, so the guard refused cache writes), and tmp is removed after the run: it is
scratch space, not a result. 1 test; mutation (tmp kept) caught. Main suite 679 passed, 3 skipped.
