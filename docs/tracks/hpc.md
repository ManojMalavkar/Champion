# Track T2 - HPC

Branch `track/hpc`, package `champion/specialists/hpc/`, tests `tests/hpc/`, config example `config/examples/hpc.yaml`, step docs `docs/steps/hpc-NN-*.md`.

Status (30 Nov 2026): `track/hpc` fast-forwarded from M0 (`909bf6d`) to `main` `e9c25cb` (M1, M2 program tools, CR-1..CR-13.1); no track commits yet; 568 tests pass on serverless. M2 is on the track, so T2.0 and T2.1 can start. Plan below waits for the user's answers to D1-D5.

## Goal
`hpc_agent`: port of the existing HPC agent (`mscript-git/Final_pakage/mscripts_data/HPC_Agent`, read only there). Slurm only through `mjob`, called as a trusted program (M2), never direct `ssh`, `sbatch`, `scancel`. Uses Champion's configured model; the old agent's `certs/` are not used.

## Source (read only)
`HPC_Agent/bin/my_tool_functions.py` (555 lines, 13 functions, each calls `mjob` with `subprocess`):

| Old function | `mjob` call | Champion step |
| --- | --- | --- |
| `get_job_details_from_file`, `check_jobid_file_in_path` | none (reads `*_jobid`, last non-empty line, `# <time> \| Jobname: \| Jobid: \| User: \| Server: \| Working Dir:`) | T2.0 |
| `jobstat(userid)` | `jobstat [user]` (column table parsed by header positions) | T2.1 |
| `single_jobstatus_by_id` / `_by_path` | `status <id\|path>` ("Job Status: X", error if "❌") | T2.1 |
| `list_completed_job_files` | `list_completed_job_files <id> <name> <user> agent` | T2.1 |
| `download_running_job_result_by_id` | `download_running <binout\|femzip> <id> <path>` | T2.2 |
| `download_completed_job_result_by_id` | `download_completed <id> <name> <user> <pattern> agent` (JSON) | T2.2 |
| `job_kill_by_id` | `kill <id> agent` (graceful D3KIL, SUCCESS/DENIED) | T2.3 |
| `job_delete_by_id` | `delete <id> agent` (scancel) | T2.3 |
| `convert_d3plot_to_femzip` / `convert_d3part_to_femzip` | `convert_d3plot_fz` / `convert_d3part_fz noconfirm` (in the working folder) | T2.4 |
| `submit_suggestion`, `list_suggestions` | none | not ported (audit log) |

Not used by the old agent but in `mjob` (D3): `details`, `mass`, `download_inf_dir`.

## Sub-steps
Each step: code + tests in `tests/hpc/` + `docs/steps/hpc-NN-*.md` + this file updated, one commit, the user's OK before the next step. Tests use a fake `mjob` script (no SSH); real checks run on the Linux machine.

- [x] T2.-1 Fast-forward `track/hpc` to `main` (`909bf6d` -> `e9c25cb`, 30 Nov 2026, user asked; 568 passed on serverless; Champion-hpc folder pulled).
- [ ] T2.0 Parsers as plain functions in `champion/specialists/hpc/parse.py`, no `mjob` call: `*_jobid` file (directory -> newest `*_jobid`; file -> itself; other file -> its folder; last non-empty line; fields `timestamp`, `jobname`, `jobid`, `user`, `server`, `working_dir`, `source_file`), `jobstat` table (columns by header position), `status` line, `list_completed_job_files` list, download JSON. Paths checked with `check_path` (read). Tests with real output samples (D4).
  Verify: `pytest tests/hpc`; full suite still passes.
- [ ] T2.1 Read only: package `champion/specialists/hpc/` with `SpecialistSpec` `hpc` (`hpc_agent`), config section `hpc` (`mjob` path, `user`, timeouts) declared by the track, `register_program` entries for `status`, `details`, `jobstat`, `list_completed_job_files` (`agent` argument always last where `mjob` supports it; job id `int`, user `string` pattern, path `path` read), tools `hpc_job_from_file`, `hpc_job_status`, `hpc_job_details`, `hpc_jobstat`, `hpc_list_completed_files`, routing hints (job id, Slurm, queue, `*_jobid`). Program trust as M2 (`champion programs trust`).
  Verify: fake `mjob` tests (arguments, parse, errors, timeout, untrusted/changed `mjob` not offered); Linux: `champion programs check`, then status and details of one running and one finished job, `jobstat` for own user.
- [ ] T2.2 Downloads: `download_running` (binout / femzip) and `download_completed` (patterns), class `edit`, target only inside an edit folder (`access: edit` path), listed in `/changes` (no undo until M3).
  Verify: fake `mjob`; Linux: one download of each kind at level 1.2; refused at 1.1.
- [ ] T2.3 Stop jobs: `kill` (graceful) and `delete` (scancel), class `remote`, approval every time, plus `mjob`'s own owner check (DENIED -> clear error).
  Verify: fake `mjob` (approve, decline, DENIED); Linux: kill a short own test job; another user's job refused.
- [ ] T2.4 FEMZIP: `convert_d3plot_fz` / `convert_d3part_fz noconfirm` in an edit folder, class `edit`.
  Verify: Linux conversion of one finished job folder.
- [ ] T2.5 Later: `submit` (class `remote`, approval every time; `~/submit_command_mjob`, CPU 64/144/192/768); skill `hpc.job_submission` (needs T5).

## Open decisions (user)
* D1 Class of query commands (`status`, `details`, `jobstat`, `list_completed_job_files`): M2 `remote` = approval every run and edit access needed. Proposal: `read` (no approval, allowed at 1.1) because they change nothing; if M2 cannot express "read but remote", that becomes a core request.
* D2 Which `mjob`: the user's installed copy on Linux (path in `hpc.mjob`, SHA-256 trusted) or the copy in `mscript-git`.
* D3 Add `details`, `mass`, `download_inf_dir` (not in the old agent)?
* D4 Real output samples from Linux for `mjob status`, `jobstat`, `details`, `list_completed_job_files ... agent` (pasted by the user) as test fixtures.
* D5 SSH inside `mjob`: M2 runs with a clean environment; `mjob` may need `SSH_AUTH_SOCK` (`env_pass`) or `HOME`. Checked in the first T2.1 Linux run.

## Risks
* `status`, `jobstat`, `details` have no `agent` mode: output has banners and emoji; parsers must be tolerant and tested on real samples.
* Without `agent`, `download_completed` / `download_inf_dir` open zenity: always pass `agent`.
* `mjob` is a bash script: M2 hashes `/usr/bin/bash` too; a bash update needs a new trust.

## Decisions
* No submit in the first version (the existing agent has none). `submit_suggestion` / `list_suggestions` not ported (audit log instead).

## Core requests (CR)
None yet. Possible: D1 (remote read without approval), number given on `main`.

## Findings and live checks
None yet.
