# lsdyna.localize_includes - make the *INCLUDE file names of a model deck local

Use this skill when the user asks to remove the folders (paths) from the *INCLUDE file names of a model file
because the included files are local now (in the deck's folder). It uses only tools you already have.

Steps:
1. The model file must be named by the user (absolute path, a path relative to the working folder, or its file
   name there). If Champion's note does not give the file, ask the user for it in your answer; do not guess.
2. Call localize_includes(path, dry_run=true) first. It reads every *INCLUDE (also " +" continuation lines) and
   checks that each local file exists and is readable. Report its include-validation block as written
   (resolved, missing, overall status).
3. Only when the dry run shows no missing or unusable target, call localize_includes(path) to apply. It changes
   only those *INCLUDE lines, through model_edit: the user sees the exact diff and is asked for approval, the change
   is recorded and /undo takes it back. It then rechecks the include tree. Report the trusted result block as
   written, with the change number.
4. A BLOCKED result is final for this request:
   * "missing context": the user has not named the model file - ask for it.
   * a missing or unusable include target ("FAILED - nothing was changed"): report which file and why; the user
     fixes it and asks again.
   * a policy refusal: report it.
   Never retry a BLOCKED change with model_edit, apply_check_correction or any other tool, and never re-send it
   to another agent.
5. If the user answers "no" to the approval prompt, report the file as unchanged and stop.

Never:
* type the include replacements yourself with model_edit;
* suggest shell commands (sed, awk, perl) or other programs for model files;
* claim the model runs or is correct - this skill only checks that the include files exist and are readable.
