# CR-21 Script runs: name a crash, keep the output before it (7 Dec 2026)

Why: on Linux (7 Dec 2026) `d3plot_disp.py` ended with "exit code 139" and no output; the script had printed
before it crashed (segmentation fault), but stdout was block-buffered and lost.

Change (`champion/execution/scripts.py`):
* `crash_note(exit_code)`: -N (no sandbox) or 128+N (bwrap) for signals 4, 6, 7, 8, 9, 11, 15 adds
  " (crashed: <name>, signal N)" to the "exit code" line; `run.json` gets `"crash"`.
* Every script run gets `PYTHONUNBUFFERED=1`, so output printed before a crash stays in the answer and run.log.

Tests: `tests/test_cr21_crash_report.py` (10 exit codes; a script that prints and then crashes with SIGSEGV:
the line is kept and the crash named). Without the variable the kept-output test fails (checked).
