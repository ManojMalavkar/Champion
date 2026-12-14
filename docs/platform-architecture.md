# Champion platform architecture review (9 Dec 2026)

User requirements of 9 Dec 2026 (24 items: memory and sessions, engineering extensibility, continuous
learning, background work, multi-user). Reviewed against branch `work/model-check` (main b7058c1 + T1.5a-MC).
Every "exists" statement below was read in the code on that branch; nothing here is built unless marked built.
Immediate priority stays the PyDyna model-check flow (PLAN.md T1.5a-MC); this document only fixes the
interfaces that are cheap now and expensive later, and orders the rest.

## 1. What exists today (verified)

| Area | Code | Behaviour relevant to the requirements |
| --- | --- | --- |
| L0 request state | `champion/memory/runtime_state.py` | Per working folder (`.champion/runtime`), one JSON per request, IDs claimed with O_EXCL, atomic replace + fsync, archive of 50, persisted approvals (`request_approval` / `resolve_approval`), `/memory unfinished` lists requests that never ended. No retrieval of earlier finished tasks. |
| L1 working memory | `champion/memory/working.py` | In process only; lost when the terminal ends. |
| L2 summaries | `champion/memory/summaries.py` | One JSON file per summary (new IDs safe across processes); `set_status` / `supersede` are read-modify-write of one file: two terminals can overwrite each other (last writer wins, no conflict detected). Superseding keeps the old item. |
| L3 preferences | `champion/memory/preferences.py` | One JSON file, read-modify-write: same lost-update risk. |
| Check history (MC6) | `champion/memory/checks.py` | SQLite, rollback journal (WAL off: NFS, as for the audit DB, CR-18), writes in one `BEGIN IMMEDIATE` transaction, reads take no write lock, schema version guard, owner + scope + context + capability/implementation on every row, owner/scope filter on retrieval. 4-process test: 100 of 100 rows. |
| Audit / changes | `champion/storage/audit.py`, `champion/tools/changes.py` | SQLite, lock wait + retries, AuditBusy; change list and /undo. |
| Access control | `champion/policy/*` | Levels, folder access, tool rules (`right`, `approval`, `sends_data_out`), approvals; memory files 700/600 under the user's home; agents cannot read `.champion`. Single user. |
| Specialists | `champion/specialists/base.py`, `registry.py` | Domain-neutral plug-in: SpecialistSpec (tools, instructions, routing hints/patterns, own config section, members). No capability contract, no version, no context requirements. |
| Knowledge | `champion/knowledge/*` | Per-agent read-only stores built by the user, MANIFEST with file SHA-256. No lifecycle (proposed / verified / superseded), no scopes. |
| Script execution | `champion/execution/scripts.py`, `pydyna/model_run.py` | Sandboxed runs (bwrap where available), bound inputs, run folder evidence, run limit 3 per user message, after-run contract hook, result.json 1.0, the three statuses kept apart. |
| Engineering context | `champion/engineering/context.py` (built 9 Dec) | Eleven independent dimensions (iteration added in the second review; user and team are owner / scope, not context), unknown = absent, never guessed; `compatible()` = the context guard. |

Domain coupling found in shared code: the orchestrator's base instructions name LS-DYNA / PyDyna
(`agents/orchestrator.py`); CR-23.7 model-file routing in `core/runtime.py` and the MC4 model-file rule in
`policy/models.py` know the LS-DYNA suffixes. The plug-in structure itself is neutral.

## 2. Requirements: where each one stands

S = supported now, C = small change, I = needs new shared infrastructure, F = future milestone.

| # | Requirement | Class | Today / what is missing |
| --- | --- | --- | --- |
| 1 | L0 per request; retrieve earlier tasks when reopening a workspace | C | L0 is per workspace and archived; only unfinished requests are shown, on request. Missing: at start, list unfinished + last finished tasks of this workspace (titles, status, evidence). Relevance ranking needs the record store (I). |
| 2 | L1 checkpoint and rebuild after restart | C | Missing: checkpoint the task card (objective, files, assumptions, open questions, pending approvals) into the L0 request file at each turn end; `--resume` rebuilds L1 from it. Raw conversation is not restored (secrets, size). |
| 3 | L2/L3 safe with concurrent terminals | I | IDs safe; updates lose writes. Needs transactions with conflict detection (revision number, refuse stale write). |
| 4 | Transactional storage, many readers, serialized writes, conflicts, crash recovery | I | Built for check history only (pattern to reuse). Open question: SQLite locking on the NFS home (CR-18 saw lock waits). |
| 5 | Personal / workspace / project / team / organization memory with access control | I | Personal (home, 700/600) and project folder for summaries exist; no principal or scope model. Check history refuses every scope but personal. |
| 6 | Core not coupled to crash / LS-DYNA / PyDyna | C | Three places in shared code (above). Move domain text and protected file types into specialist declarations, enforced by core whether or not that specialist is enabled. |
| 7 | Context dimensions independent | S (vocabulary), C (filling) | Vocabulary built and stored with check runs (solver, preprocessor known). Program / release / variant / load case: D-MC6 inference from the model path, ask when ambiguous. |
| 8 | Reusable capabilities with solver- and software-specific implementations | F (interface now) | Records already name capability `model_check` and implementation `pydyna.run_model_script`. A capability descriptor is built when a second implementation exists (user decision 11: no registry before the first flow works). |
| 9 | Orchestrator selects compatible capabilities | F | Today: routing patterns + LLM choice among specialists. Later: filter implementations by context compatibility in code, the model chooses only among compatible ones. |
| 10 | Workflows reusable across domains and tools | F | Check -> propose -> approved edit -> recheck is generic in shape; only its implementation is PyDyna. Lift it when the second implementation exists. |
| 11 | Capture authorized outcomes, failures, corrections, validation evidence | C | Check runs captured with evidence index (MC6). Missing: runs that exit non-zero; link of a correction (change number) and of a recheck (previous run id) to the run. |
| 12 | Retrieve verified experience before generating new solutions | F | Nothing is verified yet; needs the verification step, lifecycle and the context guard. |
| 13 | Candidate script / skill improvement through isolated testing | F | Sandbox runs exist; reference test decks and the check library are planned (T1.5a); Skills (T5) not built. |
| 14 | Execution success apart from engineering verification | S | MC2 status block, result.json contract, history columns `execution` / `result_schema` / `engineering`. |
| 15 | Supersede wrong knowledge, keep failure evidence | I | Summaries supersede in place; check history is append-only. Needs record lifecycle: a correction is a new record that supersedes, the old one and its evidence stay. |
| 16 | Controlled promotion of verified lessons and skills | F | Planned (memory.md lesson levels, D-MC7). Rule fixed now: promotion creates a new record in the target scope, approved by its owner; nothing is moved or edited. |
| 17 | Background tasks for open engineering questions | F | None. |
| 18 | Research papers: discovery, analysis, citations, candidate knowledge | F | None; tool rules already mark tools that send data out. |
| 19 | Background work under permissions, budgets, limits, approvals | F (interface now) | Foreground has levels, approvals, run limit. Background needs a principal, a budget per task and approvals persisted and answered later (L0 already persists approvals). Without an answer: fail closed. |
| 20 | Background tasks persistent, cancellable, recoverable | F | L0 has unfinished / close. Later: a task table with lease (claimed_by, lease_until), cancel flag, resume from checkpoint. |
| 21 | Storage interfaces: SQLite now, shared transactional DB later | I (interface now) | Check history exposes `record` / `runs` only, no SQL outside. Same rule for every new store; backend chosen by config later. |
| 22 | No in-process queue for cross-terminal concurrency | S (so far) | Coordination today is files (O_EXCL, atomic replace) and SQLite locks; the hook's thread lock is only for one process. Background queue must be a database table. |
| 23 | Authorization on storage and retrieval | C (pattern built) | Check history filters owner/scope on both. Other stores rely on file permissions only. |
| 24 | No automatic promotion of personal / restricted data | S (by design), I (enforcement for shared) | Nothing promotes; separation.py keeps engineering statements out of summaries; check history refuses non-personal scopes. Shared stores need: write to a shared scope only through promote with approver. |

## 3. Interfaces to fix now (cheap now, costly later)

1. **Record envelope** (started in check history): `id, kind, owner, scope, context, capability, implementation,
   status, evidence[] (path + SHA-256 / run folder / change / audit id), supersedes, created_at, revision,
   schema_version`. Every new engineering record uses it.
2. **Context vocabulary**: `champion/engineering/context.py` (built). Unknown stays absent.
3. **Store interface, not SQL**: each store exposes operations (`record`, `get`, `query(owner, scope, context)`,
   `supersede`, later `promote`); callers never open connections. SQLite first; a shared database implements
   the same operations.
4. **Principal passed explicitly** to stores (OS user today, organisation identity later); authorization is
   applied inside the store on write and on read.
5. **Capability and implementation ids** on every run record (built for model check); the result contract
   (result.json 1.0 + statuses) moves from `pydyna/model_run.py` to `execution/` when a second implementation
   needs it.
6. **Protected engineering file types** declared by specialists, enforced by core for every agent.
7. **Approvals only through the persisted path** (L0 RuntimeState) for anything that can run unattended later;
   no new in-memory-only approval routes.
8. **Append-only evidence**: run folders and history rows are never edited; corrections and verification are
   new records that point to them.

## 4. Incremental plan

Each stage ends with tests and a Linux check; memory stays off by default until its stage is accepted.

| Stage | Scope | Owner track | Depends on |
| --- | --- | --- | --- |
| A (now) | Finish T1.5a-MC: Linux checklist; D-MC6 context inference (program / release / variant / load case from the model path, ask when ambiguous) into the run record and history; non-zero runs in history; correction and recheck links; protected file types and orchestrator domain text moved to specialist declarations (requirements 6, 7, 11). | PyDyna + small CRs | - |
| B | Record store v1 in `champion/memory/`: envelope, transactions, revision conflict detection, owner/scope on write and read, migrations; L2 status and L3 preferences on it (or file lock + revision); L1 checkpoint into L0; workspace reopen view (1-5, 21, 23). Decide user_root location (local disk vs NFS) first. | Memory (T8.5) | A |
| C | Personal learning loop: user verification of a check result (evidence, method), proposed -> verified lesson, retrieval of verified checks and lessons with the context guard before a new script is written; check script library with reference decks and sandboxed candidate testing (11-16, personal only). | Memory + PyDyna | B |
| D | Capability descriptor and selection when a second implementation exists (second solver or tool): id, input / output contract, context requirements, implementations; orchestrator filters by compatibility in code (8-10). | Core | A, a second implementation |
| E | Shared scopes: workspace / project / team / organization, knowledge owners, promotion workflow, shared transactional database behind the same store interface (5, 16, 21, 23, 24). | Memory + Core | B, C, identity decision |
| F | Background tasks: task table with lease, budget, cancel, recovery, persisted approvals; research tasks (paper discovery, analysis, citations) producing proposed knowledge only; candidate skills tested in isolation, promoted only with approval (17-20). | Core + Knowledge + Skills | B, E for shared output |
| G | Training-data pipeline: candidate extraction from operational records, eligibility and usage authorization, verification, deduplication, privacy checks, versioned datasets, split by model lineage, vendor-neutral canonical examples exported per format, fixed engineering benchmark (section 7). | Learning data (new owner) | C, E |

## 5. User decisions (9 Dec 2026, second review)

* Q1 Storage location: local transactional storage first. SQLite WAL only on a verified local filesystem; never
  assume an NFS home is safe. Paths stay configurable; the filesystem is checked before a database location is
  chosen (Stage B: `doctor` reports the filesystem type of every memory path).
* Q2 Identity: the authenticated OS account locally, as `local:<machine-id>:<uid>` (built in check history); the
  interface takes organisation identities and groups later. A user name alone is never a cross-system identity.
* Q3 Second tool: ANSA validates the capability design; a hypothetical non-LS-DYNA solver is used only as a
  paper check. Hypothetical implementations are never described as supported.
* Q4 Shared scopes: each has an explicitly assigned authorized owner; creating a record never grants the right
  to publish it.
* Q5 Background budgets and sources: configurable; until a policy is approved, background tasks incur no
  significant compute, contact no restricted external source and take no consequential engineering action.

## 6. Branches, worktrees and ownership (verified 9 Dec 2026)

| Branch | State | Owner and responsibility |
| --- | --- | --- |
| `main` (origin 9b9f309) | Stable integration; AM5 kit and CR-24.1-24.7 pushed 9 Dec | Integration only; shared files change only through core requests (CR) |
| `work/model-check` | main + 10 commits (T1.5a-MC, review, merge of main 169a2dd); not pushed | Current model-check integration: PyDyna Model sub-agent, check history (T8.5a), CRs MC4 / MC7; merges into main after Linux acceptance and approval |
| `track/pydyna` | == main | PyDyna capabilities (`champion/specialists/pydyna/`) |
| `track/memory` | 3 commits not in main by SHA, but `champion/memory` identical to main; 217 behind | Memory, learning records, session continuity (`champion/memory/`); merge main into it before new work |
| `track/skills` | plan only, 229 behind | Skills and reusable workflows (`champion/skills/`, not created yet) |
| `track/vehicle-model` | plan only, 229 behind | Model identity, include trees, lineage (T6) |
| `track/tui` | == main | Terminal UI |
| `track/ansa-meta`, `track/hpc` | 1 plan commit each, not in main | ANSA/META (Q3 second tool), HPC jobs |
| `track/primer` | plan only | PRIMER |
| Platform / Core | no branch; CRs on the owning track, merged through main | `champion/core`, `agents`, `policy`, `execution`, `tools`, `storage`, `knowledge`, `engineering` |

Worktrees: `Champion-modelcheck` (work/model-check, clean), `Champion-memory` (track/memory, clean, stale).
`Champion-git` is a separate clone on an old `main` with 32 uncommitted files of unknown origin: untouched.

Overlap found: main's CR-24 commits (another session, 9 Dec) changed 9 files that work/model-check also changed
(model_run, scripts, Model sub-agent instructions and tools). Merged main into work/model-check (169a2dd): three
conflicts resolved; CR-24.5 (the Model sub-agent never reads model files into its context) kept, MC5 adapted
(corrections taken from the check result, SHA-256 from file_hash). Rule from now on: one owner per file area;
PyDyna files change on track/pydyna or the model-check integration branch, not both at once; before a session
starts on a branch it merges main; shared files only through a CR named in PLAN.md.

## 7. Learning and training-data foundation (requirements of 9 Dec 2026, Stage G)

Operational memory serves Champion; training datasets are produced only by a separate export pipeline
(candidate -> filter -> verify -> deduplicate -> privacy / permission check -> versioned dataset). Nothing
trains on the live database.

Needed now (Stages A-C), because it cannot be reconstructed later:
* Stable identity of everything an example would cite: principal, workspace, model root + fingerprint, script +
  SHA-256, capability + implementation, run folder + result SHA-256 (all in check history now).
* The original request (built: `requests` table, redacted, once per request) and the context dimensions.
* Failures as evidence: runs that exit non-zero or time out are recorded with a short redacted error
  (built, CR-MC7), never labelled as correct.
* Links instead of edits: recheck_of (built), correction, verification, feedback (next) as rows in `run_links`.
* Distinct statuses that are never merged: observed finding, AI interpretation, execution, result schema,
  engineering verification, user acceptance, approved shared knowledge.
* Supersede, never delete; revocation must be possible later, so records keep their ids.

Deferred (Stage G, no fields added to operational rows now): eligibility status (collected / candidate /
verified / approved for training / rejected / superseded / revoked), confidentiality class, usage and training
authorization, dataset membership and version, export formats (instruction, tool use, workflow, code,
preference, evaluation), deduplication, benchmark, model routing. These live in a separate dataset store that
references operational records by id. Default rule when it is built: no explicit training authorization = not
eligible; retrieval permission never implies training permission.

## 8. Data-leakage risks

| Risk | Where | Control (now / planned) |
| --- | --- | --- |
| One user's history shown to another | check history on a shared path | Now: retrieval filters owner + personal scope; files 600 in a 700 folder. Stage E: group-based access in the store |
| Same directory, different model | workspace continuity | Now: records carry workspace and model fingerprint; reuse compares the fingerprint, never the path alone |
| Request text with secrets or model content | `requests` table | Now: redaction, 4000-character cap; model content is never copied, only paths and hashes |
| Model content in the LLM context | Model sub-agent | Now: CR-24.5 (model_preview only), MC5 corrections from the result, file_hash |
| Personal data promoted to shared knowledge | promotion | Now: only the personal scope can be written. Stage E: promote = new record in the target scope, approved by its owner |
| Restricted data in a training set | Stage G export | Planned: explicit usage authorization per source, revocation, dataset versioning, audit of every export |
| Near-duplicate model iterations across train / test | Stage G splits | Planned: split by model lineage and fingerprint family, not by row |
| Research sources with licence limits | Stage F | Planned: source usage restrictions stored with each finding; nothing becomes a standard without approval |

## 9. Built with the reviews (9 Dec 2026)

* `champion/engineering/context.py`: context vocabulary and guard.
* Check history: owner, scope (personal only), context, capability, implementation; schema version guard;
  reads without write lock; one transaction per write. Model check records `solver: LS-DYNA`,
  `preprocessor: PyDyna`, capability `model_check`, implementation `pydyna.run_model_script`.
* Tests `tests/memory/test_memory_checks_store.py` (concurrent writers, read-only reads, newer schema refused,
  owner / scope / context on storage and retrieval, context guard). Mutations: owner filter removed -> 1 fails;
  reads allowed to create -> 1 fails.
* Second review: principal `local:<machine-id>:<uid>`; workspace; `requests` (original request, redacted);
  `run_links` (recheck_of); failed runs recorded through CR-MC7 `after_failure` (shared hook in
  `execution/scripts.py`, never changes the outcome). Mutations: recheck link off -> 1 fails; failure hook off ->
  2 fail.

## 10. API Experience Learning (user, 10 Dec 2026): review, now vs planned

Goal: Generate -> Validate -> Execute -> Observe -> Remember -> Retrieve -> Improve -> Reuse, so that Champion does
not repeat an API mistake it has already corrected. Built after the model-check Linux validation and Memory
Stage B (it needs B1's record store); nothing below the "Planned" line exists yet.

Two concepts, never merged:
* **API Knowledge** (source-grounded): what the installed software offers - classes, methods, signatures,
  parameters, versions, documentation, compatibility. Authoritative.
* **API Experience** (observed): what happened when Champion used it - failed attempts, errors, corrections,
  validated usage, version-specific limits. Evidence with a status; it never overrides API Knowledge: when they
  disagree, the knowledge (the installed catalog check) wins and the experience is flagged for review.

| Component | Owns | Exists today (PyDyna) | Does not own |
| --- | --- | --- | --- |
| Knowledge (Platform, `champion/knowledge`) + specialist catalogs | API Knowledge | `api_catalog.py` (installed ansys-dyna-core, version, signatures, no import), `pydyna_api` / `lsdyna_keywords` / `pydpf_*` collections, `lookup_api` | experiences |
| Specialists (PyDyna; later ANSA, META, PRIMER) | generation, validation, execution for one software; their catalog and validator | `api_check.check_source` (unknown member / call = error against the installed catalog), run tools, run folders | storage of experiences |
| Memory | API Experience records, their status and links | run evidence only (below) | API facts, scripts |
| Script library (PyDyna `library.py`, T1.5a-F; `templates.py` = checked starters) | script versions (id + SHA-256), execution / test / verification / acceptance records, states up to ENGINEERING_VERIFIED / ACCEPTED | `library.py` store `~/.champion/pydyna/library` (HMAC), `/library`, `/accept`, `library_search`; linked to check history by SHA-256 + run folder (Phase R, 14 Dec) | findings, corrections, rechecks (memory) |
| Skills | reusable multi-step workflows built on library scripts | plan only | single scripts |
| Orchestrator | retrieval before generation, capability selection | routing only | storing |

No second script library or skill registry: library entries and skills reference experience records by id.

### Captured now (evidence for later learning, per run folder; memory on or off)
| Item | Where |
| --- | --- |
| Software / library and installed version | run.json `environment` (CR-MC8, 10 Dec: python + ansys-dyna-core, numpy for model checks) |
| Script and version | run folder copy of the script + SHA-256 in run.json |
| Original request | run.json `request` (10 Dec) and check history `requests` |
| Validation outcome before the run | run.json `findings` (static + catalog check) and `review` |
| Execution outcome, error | run.json exit code / crash / time limit, run.log; failed model checks in check history `error` |
| Corrections and recheck | run.json `trace` (10 Dec), check history `run_links` |
| Engineering context, capability | input_facts `model_context`, check history context / capability / implementation |

### Lost today (would be gone permanently) and the decision
| Lost | Decision |
| --- | --- |
| Package versions of a run | **Fixed now** (CR-MC8, opt-in per script tool; on for run_model_script) |
| Request text and check -> correction -> recheck links without memory | **Fixed now** (run.json `request`, `trace`) |
| Scripts refused by `check_pydyna_script` before any run (the most common API mistake: unknown method) and their content once rewritten | **Planned, Stage C first item** (an `after_check` hook on the validator writing an attempt record: script SHA + copy, catalog version, findings). Not built now: it needs a store, and the change list already keeps edited script versions for undo during the chat |
| Which later script fixed a failed one | Planned (attempt -> correction link, same as model corrections) |
| PyDyna versions for run_pydyna_script / DPF runs | Planned (turn CR-MC8 on per tool after Linux validation) |

### Planned (Memory Stage C, after B; PyDyna first)
API Experience record (one envelope type of Stage B's store, linked, never edited): software, distribution,
installed version, applicable version range, API symbols used (from the catalog check), script SHA-256 +
evidence path, request id, validation outcome, execution outcome, error, established cause (or "not
established"), corrected usage (symbol + script SHA-256), validation evidence, context dimensions, capability,
user verification status, supersedes. Captured only for meaningful events: a refused or failed script, a
correction that then validated, an incompatibility, a validated reusable solution - never every call.

Retrieval before generation (specialist step, orchestrator selects): identify software + installed version ->
API Knowledge (catalog, docs) -> experiences with the same software, a matching version range and capability ->
present them as "observed earlier (status ...)", never as API facts -> generate or adapt -> validate with the
existing check (the gate) -> run -> record the new outcome. One success is evidence, not proof of compatibility
or engineering correctness; superseded experiences are not offered as current.

Reuse: a script validated and reused -> proposal to the script library (tests generated, run in isolation,
`checked_with` versions) -> approval -> library entry; workflows of several -> Skills proposal (Stages C/F,
approval and versioning rules). Never automatic.

Multi-domain: experiences and library entries are keyed by software + version + capability + context; a PyDyna
experience is retrieved only for the same distribution and a compatible version, never for PAM-CRASH or another
solver. The record envelope and retrieval interface are shared (Platform); catalog, validator, capture points and
versions are per specialist.

Training (Stage G): experiences are candidates only through the separate export pipeline; failed attempts keep
their failed status; versions stay traceable; nothing exported without authorization.

### Conflicts and dependencies found
1. The script library is code inside each specialist (`templates.py`, immutable, written only by a reviewed
   commit). Promotion of a validated script therefore means a reviewed code change - consistent with the
   approval rule, but ANSA / PRIMER would each need their own; a shared library interface is a Platform decision
   at Stage D (second tool), not now.
2. API Experience needs Stage B's record store (envelope, revisions, owner / scope); it must not get its own
   SQLite file like check history did (check history moves onto the store in B1).
3. The catalog check is the gate: an experience that says "method X works" while the installed catalog has no
   X is ignored and flagged.
4. Version identity: today ansys-dyna-core version is read from Champion's own Python for the catalog and from
   the run interpreter for runs; they can differ (`execution.scripts.python`). Both are recorded; a mismatch must
   be shown before retrieval relies on either.

