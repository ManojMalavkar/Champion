# CR-23.6 After-run hook and the run limit per user task (9 Dec 2026, T1.5a step 6)

* `ScriptRun.after_run(context, run_folder, record) -> (ok, lines)`, called after a passed run; `ok` false or an
  exception -> the run is FAILED (fail closed); run.json `after_run` {ok, lines}; the lines are in the result.
  T1.5a-A uses it for the result.json contract.
* `execution.scripts.max_runs_per_task` (default 3 = 1 run + 2 repairs, 1-10): every script run of one user
  request counts, whatever the tool, the specialist or the script (`ChampionContext.task_runs`, reset in
  `ChampionRuntime.ask`). The next run is refused before any prompt ("Stop repairing; report the last failure");
  refused runs (static check, inputs, limit) do not count. The result shows `Script runs in this task: N of 3`.
  CR-22 (stop after 2 specialist failures) is unchanged and independent: a FAILED run is a tool result.

Tests `tests/test_cr23_6_after_run_and_cap.py` (7); with the limit and the fail switch removed, 4 fail (checked).
