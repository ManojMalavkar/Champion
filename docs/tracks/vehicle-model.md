# Track T6 - Full vehicle model (crash model handling)

Branch `track/vehicle-model`, library `champion/lsdyna/`, agent package `champion/specialists/model/`, tests `tests/vehicle_model/`. Status: can start now (M0 done).

## Goal
Pure Python library for LS-DYNA models of 1-8 GB, reused by PyDyna (T1.5) and PRIMER (T4.4), and a `model_agent` for whole-model questions. Ideas from crash-simulation-agent (keyword scanner, entity graph, numbering ranges), read only there.

## Sub-steps
- [ ] T6.1 Streaming keyword index for files of 100 MiB or more, cached beside the model (management keywords only, never the ~20M nodes and elements); include-file tree.
- [ ] T6.2 `model_agent` with `model_outline`, `model_find`, `model_read_range`; hard limit `pydyna.max_model_bytes`.
- [ ] T6.3 Numbering ranges per include file; PART -> SECTION -> MAT graph.
- [ ] T6.4 Compare two iterations (includes, parts, materials changed).
- [ ] T6.5 Keyword-aware edits on the streaming patch engine of `file_edit`, with diff, approval and undo.
- Verify (track): outline and find on a model over 1 GB; the second question uses the cached index.

## Decisions
* 9 Dec 2026, user (PLAN.md T1.5a-MC, D-MC1): this track owns canonical model identity, fingerprints, include relationships and lineage. The include scanner is PyDyna's `champion/specialists/pydyna/model_files.py` (`model_tree`, and `model_identity` from step MC3: SHA-256 per readable file, fingerprint of the sorted "relative path SHA-256" lines, "incomplete" when a file was not read). T6.1 reuses or moves it behind the same functions; it does not write a second scanner. Memory and PyDyna only reference the fingerprint. Open for T6: lineage (parent model), identity across moved folders (relative paths), the numbering-range identity of the decision below, hashing time for 1-8 GB models (cache beside the model).
* Index only management keywords; a model's numbering range per include file is its stable identity across iterations (user's convention).

## Core requests (CR)
None yet.

## Findings and live checks
None yet.
