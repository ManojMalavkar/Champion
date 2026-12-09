# T1.5a AM5 acceptance kit (9 Dec 2026)

`tests/acceptance/am5.py` (not in the champion package, never given to Champion):
* `make <folder>`: `model/` (the deck tree to grant read access to), `restricted/` (an include the model names
  but the user does not grant), `expected/` (expected.json, EXPECTED.md - never granted). The model: nested
  relative includes, `*INCLUDE_PATH_RELATIVE`, `*INCLUDE_TRANSFORM`, a name continued with ` +`, a repeated
  include, a missing include, an unauthorized include, 6 readable materials in fixed and free format (with a
  `_TITLE` variant), 7 parts of which 2 reference materials not in the readable files (99 nowhere, 6 only in the
  unauthorized file).
* `evidence <folder> --work <working folder> --since <ISO> [--audit <db>]`: copies every run_model_script run since
  the start (generated script, run.log, run.json, result.json, model_files.json), lists the audit rows, writes
  `evidence/AM5_EVIDENCE.md` with hints against expected.json (the tester decides).

The expected answers are checked by independent means in `tests/pydyna/test_t15a_am5_kit.py` (5): Champion's
include tree equals the expected hierarchy; a separate materials script run through run_model_script finds
exactly the expected materials; a second parser gives the expected undefined references; the three questions
route to PyDyna -> Model; the answers lie outside the granted folder and the evidence report is produced.

Fix found by the kit (model_files.py): an include named `../restricted/x.k` was reported "missing" because a
later search folder (the include path) had no such file, although the first place LS-DYNA would look has no read
access. Now the first candidate without read access makes the include "not authorized" (Champion cannot look,
and a later readable match could be the wrong file). Before the fix the hierarchy test failed (checked).
