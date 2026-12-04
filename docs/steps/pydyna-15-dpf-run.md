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

## T1.4b: keep the server (user, 1 Dec 2026)

"On first chat if it starts then don't close it after terminal closed; if it is idle for long then only
close, because it takes some time to start the server."

* The server runs detached: own session (no SIGHUP when the terminal closes), output in
  `server.log` (not a pipe, which would end with Champion). `/exit` no longer stops it.
* `server.json` in `pydyna.dpf_server_state_dir` (default `~/.champion/dpf_server`, mode 0700): ip,
  port, pid, process group, command, last use, lease. Every chat reuses the server when its process is
  alive (a zombie counts as stopped), its port answers and it was started with the same command;
  otherwise what is left is stopped and a new one started. One decision at a time (`server.lock`).
* Watchdog (detached, stdlib only, started with the server): stops it after
  `pydyna.dpf_server_idle_minutes` (default 120) without a run and removes `server.json`; ends when
  the server ends or another server replaces it. A run holds a lease (its time limit + 60 s), so a
  server in use is never stopped; the idle time counts from the end of the last run.
  `dpf_server_idle_minutes: 0`: stop when Champion exits (T1.4a behaviour).
* By hand: `python -m champion.specialists.pydyna.dpfctl status` / `stop` (`--state-dir DIR`).
* Run output: "already running, reused" or "started by Champion now", and "kept running; stops after
  N min without a run".

Tests: 20 (fake server now listens on a free port and accepts connections): reuse in a new chat after
`/exit`, idle stop, runs keep it alive, lease, idle 0 at exit, dead server / other command / port that
does not answer -> new start, zombie is not alive, status and stop. Mutations 10, all caught.
Not tested here: a real terminal close (by design: own session) and the real DPF server.

## T1.4b.1: "DPF run" reaches PyDyna (Linux, 1 Dec 2026)

Linux on `8d2f49f`: 20 tests passed; "DPF run" was answered by Champion ("I can't run Python scripts
myself"), so no server started (`status`: none, correct). Causes: the PyDyna, DPF-Core and DPF-Post
descriptions still said they do not run scripts; the top-level route words had `pydpf` but not `dpf`.
Fixed: descriptions say DPF scripts run on the DPF server with the user's approval; `dpf` in the
route; routing hint "run the PyDPF script energies.py". `python -m ...dpf_run` warned (runpy: module
already imported by the package): new `champion.specialists.pydyna.dpfctl status|stop`.
Tests 22; serverless 912 passed, 5 skipped.

## T1.4c: slow start, port from the socket, the user's own server (Linux, 1 Dec 2026)

Linux: Champion's start failed with "printed no address in 120 s"; a test showed the server does print
"server started on ip ... and port ..." to a file (with or without `stdbuf`), only later than 30 s and
120 s; the user's own server (pid 1365750, port 42203) was running all along.

* `dpf_start_timeout_seconds` default 600 (was 120).
* While starting, Champion also looks for a listening TCP socket of the server's process group
  (`/proc/<pid>/fd` and `/proc/net/tcp`, `tcp6`, IPv4-mapped addresses as IPv4): ip and port without
  the address line. `start_seconds` in `server.json`.
* `dpf_server_adopt: true` (default): before starting, Champion uses the user's own running
  `Ans.Dpf.Grpc.exe` of the same install folder as `dpf_server_command` that listens and answers.
  Recorded as adopted: no watchdog, never stopped (`dpfctl stop` only forgets it).
* A server that ends during the start: its log is read again after it ended (the last lines were
  lost before). The script is collected (no `<defunct>`).
* `_kill_group` never signals group 0 (the caller's own), 1 or Champion's own group.

Tests 27 (quiet server found by its socket, own server adopted / other install not / adoption off,
adopted server survives stop and exit, IPv6 listener on all addresses, guard). Serverless 917 passed,
5 skipped.

## T1.4d: the run gets LD_LIBRARY_PATH; the approval names the real server (Linux, 1 Dec 2026)

Linux on `4155df8`: routing, template, checks, file_edit with the real SHA-256 and the approval were
right; the run failed at once: exit 127, "libpython3.11.so.1.0: cannot open shared object file"
(Champion's venv Python uses ANSA's shared Python; the clean environment had no LD_LIBRARY_PATH). The
approval said "started now" although the user's own server was running, and the call took 470 s.

* `pydyna.dpf_run_env` (default `[LD_LIBRARY_PATH]`): names copied from Champion's environment into the
  run, like `coder.check_env` for run_check; the fixed names (`CHECK_ENV_FIXED`: PATH, HOME,
  LD_PRELOAD, ...) and DPF_DEFAULT_GRPC_MODE are refused. Audit: names only.
* The approval names the server that will be used: running (Champion's or your own), "your own
  server at ip:port (pid; Champion never stops it)", or "started now with ...; starting can take
  several minutes".
* Open: why the 4155df8 chat did not adopt the user's server (own_servers found it from the shell);
  `server.json` after that run will tell.

## Linux live run PASSED (2 Dec 2026, `b190962`)

* `dpfctl status`: the user's own server 10.106.20.128:42203 (pid 1365750) adopted; no server started.
* "Run energies.py" (second turn): DPF-Core `check_dpf_script` -> `run_dpf_script`; approval named
  "running at 10.106.20.128:42203 (your own server; Champion never stops it)"; run 201 s; PASSED;
  `energies.csv` 1002 lines (header + 1001 steps), first row `0.0,295250.125,2.517...,295252.65625`.
* Open (T1.4e): (1) "Run energies.py" matched no route; the orchestrator rewrote the task; PyDyna
  answered 0 chars, then claimed "waiting for your approval" without calling DPF-Core (no prompt was
  shown). (2) Champion's summary added facts not in the CSV ("295 kJ", "over the first second",
  "kinetic drifts down"; internal energy rose from 2.5 to 1151 in the shown rows).

## T1.4e: "run <name>.py" routing, no invented approvals, results as written (2 Dec 2026)

Linux 2 Dec: "Run energies.py" matched no route (no DPF word); Champion rewrote it, PyDyna answered
0 chars and then said the run was waiting for approval without calling DPF-Core (no prompt appeared).
Champion's summary added "295 kJ", "over the first second" and "kinetic drifts down", none in the CSV.

* `RUN_ROUTE` ("run / re-run / execute / launch [the|my] [pydpf|dpf|python] [script] <name>.py"):
  a PyDyna route and a DPF-Core member route, so Champion and PyDyna pass the words on unchanged
  (CR-16 / CR-16.1); the Code sub-agent no longer matches run requests; "PyDPF-Post" ones go to DPF-Post.
  Routing sees only words: `run_dpf_script` refuses a file that does not import `ansys.dpf`
  ("not a PyDPF script"), before checks and approval.
* PyDyna rule: only a `run_dpf_script` result can say a run waits for approval, was approved or
  declined, passed or failed. DPF-Core / DPF-Post rule: report the run as returned; never add units,
  time units, physical meaning or trends the output does not state.
* `run_dpf_script` result: for each written text file (.csv .txt .tsv .dat .json .log, up to 200 MB)
  its line count and first 5 lines as they are, so the answer quotes the file.

Tests 41 (routing table, "Run energies.py." reaches DPF-Core word for word with no other model call,
non-DPF script refused with no approval, preview, rule texts); mutations E1-E6 caught. Serverless
931 passed, 5 skipped.

Linux 2 Dec on `1464a77`: "Run energies.py." -> pydyna_agent and pydyna_dpf_core_agent with the exact
words; approval named "running at 10.106.20.128:42203 (your own server; Champion never stops it)";
run 42.5 s; exit 0, PASSED; answer relayed unchanged with "energies.csv (1002 lines)" and its first 5
lines as written, no units. Minor: DPF-Core read energies.py twice before check_dpf_script.

## T1.4f: the server's own port, never a helper's; one lease per run (2 Dec 2026)

Linux 2 Dec: Champion started the server (start 15.5 s) and recorded 127.0.0.1:59257, pid 1534737,
a localhost port of another process in the server's group (likely the licence client); the real
server, Ans.Dpf.Grpc.exe pid 1534632, listened on 10.106.20.128:43659. The run failed:
"service is currently unavailable".

* The socket lookup takes only sockets of processes running `Ans.Dpf.Grpc` / `Ans.Dpf.Grpc.exe`.
* `usable()` also requires the recorded pid to run the DPF server program or its start script, so
  the bad Linux record is not reused: its group (Champion started it) is stopped and a clean server
  is started.
* Leases: one per run (`leases` in server.json, `busy_until` = the latest); a run ending removes only
  its own, so two chats running at once keep the server leased.

Tests 43 (real layout: start script, helper listening first, quiet server program; a helper record not
reused; two leases); mutations F1-F4. Serverless 933 passed, 5 skipped.

Linux 2 Dec on `b7ea7e8`: 43 tests passed. "Run energies.py": approval "started now with
.../Ans.Dpf.Grpc.sh; starting can take several minutes"; Champion started the server in 157.6 s (more
than the old 120 s limit; T1.4c's 600 s default needed); recorded 10.106.20.128:34903, pid 1661108
(the server program), pgid 1661105, `leases` {} after the run; exit 0, PASSED, energies.csv 1002
lines. Pending on Linux: reuse by a second chat, two chats at once, `dpfctl stop`, the idle stop.

## T1.4h: no <defunct> start scripts (2 Dec 2026)

Linux 2 Dec 2026: start scripts of servers stopped by the idle watchdog or by `dpfctl stop` (other processes)
stayed `<defunct>` while the chat that started them ran, because only a stop inside the chat collected them.
Now `reap_children()` collects every exited start script of ours; a daemon thread (`champion-dpf-reaper`,
every 5 s, started with the first server) calls it, and so do `obtain_server` and `stop_server`. A running
server is never touched. Tests `tests/pydyna/test_pydyna_t14h_reap.py` (2): a script killed from outside is
reaped by the thread; exited scripts are collected and running ones kept. Mutation H1 (no reaping) caught.

Linux check (pending): start a server with a run, stop it with `dpfctl stop` in another terminal, wait 10 s,
`ps -u $USER -o pid,stat,args | grep -i '[A]ns.Dpf'` shows no `Z` line for it while the chat is still open.

## T1.4i.1: plain run requests are run by Champion (3 Dec 2026)

Linux 3 Dec 2026: with the T1.4i rule DPF-Core (atlas/gpt-oss-120b) still did filesystem_read and
check_dpf_script before run_dpf_script. Now `PLAIN_RUN` (champion/specialists/pydyna/__init__.py) matches a
message that is only a run request: optional "please", run / re-run / execute / launch, optional the/my/this/
that, an optional kind word, optional "script", one file name `x.py` (or `./x.py`), optional . or !. The kind
word chooses the agent (none, python, dpf, pydpf: DPF-Core; pydpf-post, dpf-post: DPF-Post; pydyna, deck:
Code). Champion runs that agent's run tool itself (CR-15 direct answer, CR-15.2 `final=True` on main): no
model call before the approval; the tool's result (PASSED/FAILED, files, preview, or the refusal) is the
answer under "... answered directly with run_dpf_script". Paths with folders, several files or more words
("run it and plot ...") go to the models as before. The T1.4a DPF tests keep the model path
(`direct_answers: false` in their config); 8 new end-to-end tests use the direct path. Tests: 22 in
tests/pydyna/test_pydyna_t14i_direct_run.py, 51 in tests/pydyna/test_pydyna_t14a_dpf_run.py. Mutations J1-J4
caught. Serverless track suite 1023 passed, 5 skipped.

## M3e.5: DPF runs are M3 runs (4 Dec 2026)

run_dpf_script keeps its checks before anything else (script in the working folder, good name, imports
ansys.dpf, check_dpf_script and code_check, server command set) and then runs through M3 like a PyDyna
script: M3 static check (network allowed), the reviewer (execution.scripts.review), bwrap with the network
SHARED (gRPC to the DPF server; bwrap cannot limit it to one address), the approval prompt (now also: run
folder, sandbox line, the server line as before), then the server is obtained (reuse/adopt/start, lease), a
copy of the script runs in `champion_runs/<date-time>-<name>-<sha8>/` under the guard (writes only there, no
programs), Champion's prelude connects to the server (CHAMPION_DPF_IP/PORT), the lease ends (always),
run.json, and `/undo` removes the run folder.

What changes for you: the CSV of energies.py is written in the run folder (the result names it), not next
to energies.py. The binout is read by the DPF server, which Champion starts outside the sandbox, so the
sandbox does not limit what the server reads.

Tests (tests/pydyna/test_pydyna_t14a_dpf_run.py, 55): the 51 earlier tests on the new path (fake Python now
reads the address from the environment and writes in the run folder) and 4 new: run folder + guard/connect
label + sandbox line + undo; a refusing reviewer stops before any server starts; the guard stops a DPF
script writing outside its run folder (real Python); the prelude. Mutations L1-L4 caught (no network, lease
never ends, no reviewer, no prelude). Serverless track suite 1039 passed, 7 skipped.

Linux checks (pending): full suite; then `champ pydyna chat`, "Run energies.py": prompt with
"OS sandbox bwrap (network allowed; ...)" and the server line, `y`, PASSED, energies.csv (1002 lines) in the
run folder. If ansys.dpf.core writes or starts a program outside the run folder when it connects, the
result shows "Champion guard: ..." or a bwrap error: paste it.

## T1.4j + M3b.1: input paths and facts for the reviewer (4 Dec 2026)

Linux 4 Dec 2026: the reviewer refused "Run energies.py": (1) a hard-coded binout path outside the run folder
not named in the request, (2) the DPF server connection as an unrequested external service. (1) was a real
gap: the DPF server (outside the sandbox) reads the binout for the script, and nothing checked that path
against the user's access level.

* T1.4j: every absolute path written as a plain string in the script (and the fixed leading part of an
  f-string such as f"/data/{name}") must be readable under the access level; otherwise the run is refused
  before the reviewer, the prompt and the server: "not run: energies.py names <path>, which the DPF server
  would read for the script, but your access level does not allow reading it ... /access add PATH read".
  Paths built at run time are not seen by this check (the reviewer reads the script; the guard and sandbox
  still stop writes).
* M3b.1 (main): the reviewer gets "Facts from Champion (trusted)": Champion itself connects the script to its
  own DPF server; the server reads the result files the script names; the paths Champion checked; the script
  writes only in its run folder. The facts are in the review record key, so the cached refusal is not reused.

Tests: 3 new in tests/pydyna/test_pydyna_t14a_dpf_run.py (58): a path outside is refused before anything;
a granted path runs and the reviewer gets the facts with that path; which strings count. The guard test now
builds its outside path at run time. Mutations P1-P2 caught. Serverless track suite 1043 passed, 7 skipped.

Linux: the binout of energies.py is in /nobackup/people/t0018k6/script/Github_repo/LLM/results, which is
not one of the granted folders: grant it once with
`/access add /nobackup/people/t0018k6/script/Github_repo/LLM/results read` (and `/access save` to keep it).
