# CR-23.5 Read log (9 Dec 2026, T1.5a step 5)

The guard records the real paths of files a script opens for reading (Python-level `open` audit events), at most
2000, leaving out the run folder, devices, Champion's Python (sys.prefix, base_prefix, exec_prefix) and
site-/dist-packages; at exit it writes `.champion_reads.json` in the run folder (not listed as a written file).
run.json `read_files`: `{"complete": false, "scope": ..., "paths": [...]}`; the result has
`files read (Python-level log, partial): N: names` or `files read: not known (...)` (e.g. `os._exit`).

Limits, stated in `scope` and never hidden: reads by native code and by the DPF server are not seen; the log is
written in the script's own process, so a script could change it; it is evidence, not an enforcement (the OS
sandbox and the input checks enforce).

Tests `tests/test_cr23_5_read_log.py` (2); with the read hook removed 1 fails (checked).
Also: docs/steps/cr-23-4 corrected (5 tests fail with its checks removed, not 6).
