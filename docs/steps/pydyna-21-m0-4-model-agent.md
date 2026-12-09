# T1.5a-M0.4 The Model sub-agent (9 Dec 2026)

PyDyna leads five sub-agents; the new Model (`pydyna_model`) answers any question about what an LS-DYNA model
and its include files contain by working out a method, writing a task-specific script (plain Python or PyDyna),
checking it and running it with run_model_script; there is no tool or template per question.
Workflow in its instructions: requirement -> model_files (include tree, access per file) -> method (card layouts
from lookup_keyword / keyword_fields, never guessed) -> script in the working folder (reads only "ok" files from
model_files.json, keyword format rules, source file per item, result.json contract 1.0) -> run_model_script ->
on FAILED fix and run again within the 3 runs per request -> answer only from result.json and Champion's lines
(NOT READ / INCOMPLETE copied, "Engineering correctness: not verified").
Tools: model_files, lookup_keyword, keyword_fields, search_keyword, lookup_api, search_pydyna_api,
filesystem_read, file_create / file_edit / file_write (code_check on every write), code_check, run_model_script.
Routes: MODEL_QUESTION_ROUTE (a model file path + a content word, no file-operation word); the Keyword route no
longer takes messages that name a model file.

Tests `tests/pydyna/test_t15a_m0_model_agent.py` (9, AM4); `test_pydyna_tools` updated for five sub-agents and the
two new tool rules (intended). With the Model route removed, 5 fail (checked).
Not tested here: a live model writing the script (needs the LLM): AM5 on Linux.
