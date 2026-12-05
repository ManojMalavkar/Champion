# PyDyna 14: member routes, explain answers, Code reads files, DPF writes scripts

Date: 30 Nov 2026 (user: "Build CR-16.1, T1.2.6, T1.3.2, T1.1.4"). Branch `track/pydyna`.

## Linux 30 Nov 2026 (`4de8e28`)

* "Explain *MAT_024.": CR-16 sent it word for word, PyDyna sent "MAT_024" to Keyword, which returned
  the fields table.
* Shell part: shell_part.py existed (an old version with nodes 1, 2, 2, 1 and a title); file_create
  refused; Code had no read tool and gave file_write an invented SHA-256; then an InternalServerError
  at 222k tokens.
* "Write a PyDPF script energies.py ...": PyDyna told DPF-Core to use pandas and global_energies.csv;
  DPF-Core had no file tools, so no file was written.

## What

* CR-16.1 (main `eeca5dd`, `5e5fa14`) used for PyDyna: `route_patterns` on the four sub-agents.
  * Keyword: a `*KEYWORD` and no script, code, .py, write, build, deck or DPF words.
  * Code: script, python or a .py name, and no DPF words.
  * DPF-Post: "PyDPF-Post" / "DPF-Post".
  * DPF-Core: pydpf, dpf, binout, d3plot (not DPF-Post).
  * None or several: PyDyna's model decides (e.g. "Which material model for aluminium extrusions?").
* T1.1.4: Keyword rule: "explain", "what is", "when to use" or a comparison never uses keyword_fields;
  lookup_keyword, then an answer in its own words with units and sources.
* T1.2.6: Code has `filesystem_read` (text and SHA-256). Rule: if file_create says the file exists,
  read it and file_write with that SHA-256 when the user named the file, else ask; never invent a SHA.
  file_write replaces a file, so Champion asks for the user's approval (core policy).
* T1.3.2: DPF-Core and DPF-Post have `filesystem_read` and the guarded `file_create` / `file_edit` /
  `file_write` (same path rules and correction cycles as Code). After every write Champion runs
  `check_dpf_script` (path) and `code_check`. Guard: "both checks" is code_check plus one script
  check (check_pydyna_script or check_dpf_script). Rules: keep the user's file and binout names and
  output; no pandas unless asked. Without edit access (1.1) the file tools are not offered.

## Tests

`tests/pydyna/test_pydyna_t130_routes_files.py` (17): the nine Linux-style messages route to one
sub-agent or none; Explain goes to Keyword with the user's words and the group model is not called;
Code reads an existing file, gets its SHA-256 and replaces it after approval, checks run; Code at 1.1
reads but cannot write; DPF-Core saves energies.py and Champion's checks are in the result
(check_dpf_script ok); a bad name (pandas.py) is BLOCKED; at 1.1 DPF has no file_create;
check_dpf_script counts as the script check. Updated: tool lists, Code-only-writes rule
(now Code and both DPF agents), guard/templates tests run with `member_routes: false` (they script
PyDyna's own model). Mutations 13, all caught. Serverless track 862 passed, 5 skipped.
