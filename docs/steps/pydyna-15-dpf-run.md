# PyDyna 15: T1.4a Champion runs a checked PyDPF script on its own DPF server

Date: 1 Dec 2026 (user: "Build T1.4a with Champion venv and insecure mode"). Branch `track/pydyna`.

## Why

Linux 1 Dec 2026: the user's DPF Server 2026 R1 is started with `Ans.Dpf.Grpc.sh`, which prints
"server started on ip 10.106.20.128 and port 42203 with pid ..." (the port changes at every start).
The user wants Champion to run DPF scripts and find ip and port by itself. Champion's venv
(ansys-dpf-core 0.16.3) connects only with `DPF_DEFAULT_GRPC_MODE=insecure`; its default mTLS gave
"Configured for mTLS but ANSYS_GRPC_CERTIFICATES is not defined" (the workshop_june25 venv connected,
server version 11.0).

## What

* `champion/specialists/pydyna/dpf_run.py`, tool `run_dpf_script(path)` for DPF-Core and DPF-Post
  (policy: right edit, approval always; offered only with edit access; not for the Code agent).
  1. Only a .py in the working folder (guard path rules); `check_dpf_script` and `code_check` run
     again on the file as it is now; any problem: not run, no approval asked.
  2. Approval every run (class `check`): path, SHA-256, server (running at ip:port or "started now
     with <command>"), gRPC mode, time limit. No approver or a no: nothing runs, no server starts.
  3. After the yes: the server is started once per chat with `pydyna.dpf_server_command` and
     `pydyna.dpf_server_env` (NAME=value, server only); ip and port from its own line; it is reused in
     the chat and stopped when Champion exits (`atexit`, process group). A server that exits or prints
     no address in `dpf_start_timeout_seconds`: error with its last output.
  4. The script runs with `pydyna.dpf_python` (default: Champion's Python) through a wrapper:
     `dpf.connect_to_server(ip, port, as_global=True)`, then `runpy` on the unchanged script; in the
     working folder, Champion's clean environment, limits (`dpf_run_timeout_seconds` 600,
     `dpf_max_memory_bytes` or `execution.max_memory_bytes`, CPU, file size, output cap);
     `DPF_DEFAULT_GRPC_MODE=insecure` only when `dpf_grpc_mode: insecure`. A script changed after the
     yes is not run.
  5. Result: server and mode, exit code, time, output, "Files written or changed in the working
     folder: ...", "Run: PASSED/FAILED". Audit: path, sha256, server, grpc_mode, exit code.
* Config (`pydyna` section, `config/examples/pydyna.yaml`): `dpf_server_command`, `dpf_server_env`
  (a list, because the config loader keeps only known keys of a mapping), `dpf_grpc_mode` (mtls |
  insecure, default mtls as in DPF), `dpf_python`, `dpf_start_timeout_seconds`,
  `dpf_run_timeout_seconds`, `dpf_max_memory_bytes`; checked by `config_problems`.
* DPF rules: run_dpf_script when the user asks to run or for results; never ask for ip or port; never
  add connect_to_server to a script; report only what the run shows; after a failure fix with
  file_edit and run again only if asked. Template `binout_global_energies` docstring says Champion runs
  it (SHA-256 updated).
* Limit: no sandbox before M3; a checked script runs with the user's rights; the approval is the guard.

## Tests

`tests/pydyna/test_pydyna_t14a_dpf_run.py` (12) with a fake server script (prints the Linux lines) and
a fake Python (records argv and the mode, writes a CSV): ip/port from the server line; env to the
server; one approval with SHA and mode; audit; second run reuses the server, `stop_all` stops it;
mtls sets no variable; no / no approver: nothing runs, no server; failing check: no approval; changed
after the yes: not run; server that exits, stays quiet (timeout) or is not configured; bad name,
outside path (also at level 2.2); not offered at 1.1; wrapper text; config checks. Mutations 15, all
caught. Serverless track 902 passed, 5 skipped. No real DPF server here: Linux run pending.
