# M3c: undo of a script run (2 Dec 2026)

Every M3 script run is one change-list entry (`/changes`): action `created`, path the run folder, detail
"run folder, N file(s) written by the script, exit code E", undo kind `run_folder` with the SHA-256 of every
file in the folder after the run (the script copy, run.log, run.json and the script's files). The run
result ends with "Change #N: the run folder; /undo removes it while its files are unchanged".

`/undo` (or `/undo N`) removes the run folder only if it holds exactly those files with the same SHA-256;
an edited, added or removed file refuses the undo ("changed after the run (...); not removed"), and
nothing is removed. Links and special files in the folder also refuse it. An undo is itself recorded.

The script itself (in the working folder) is never touched by the undo. M2 program tools keep their
"cannot be undone" note.

Tests in `tests/test_m3_scripts.py`: a run is one change and undo removes its folder; undo refused
after an edit, an added file, a removed file. Mutations D1-D3 caught. Serverless main suite 662 passed,
1 skipped.
