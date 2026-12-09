# CR-24 AM5 round-1 fixes (9 Dec 2026)

Findings from the Linux AM5 round 1 (PLAN.md "AM5 round 1"); each fix is a separate commit with tests that fail
without it.

## CR-24.1 Approval answers and whole error lines
* `make_approver`: y / yes approve; n / no / empty (default) refuse; anything else (e.g. "\x1b[Cy", an arrow key
  then y) prints "... is not a valid answer: type y (yes) or n (no)" and asks again, at most 3 prompts, then no.
  EOF / Ctrl-C = no. Typed-ahead input is still discarded.
* `format_event`: an ERROR / BLOCKED / STOPPED tool line shows the whole first line and "[+N more chars]"
  instead of a cut at 160 characters (round 1 showed "passed on unchanged by" without the group name).
* Tests `tests/test_cr24_1_approval_input.py` (4); 3 fail on the old code (checked).
