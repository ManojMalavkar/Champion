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
| Engineering context | `champion/engineering/context.py` (built 9 Dec) | Ten independent dimensions, unknown = absent, never guessed; `compatible()` = the context guard. |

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
| F | Background tasks: task table with lease, budget, cancel, recovery, persisted approvals; research tasks (paper discovery, analysis, citations) producing proposed knowledge only (17-20). | Core + Knowledge | B, E for shared output |

## 5. Decisions needed from the user (before stage B / E / F)

* Q1 Where `memory.user_root` lives on Linux (NFS home or local disk): SQLite locking on NFS is the main risk for
  requirements 3-4.
* Q2 Identity of a user in multi-user mode (OS account or organisation login) and who administers scopes.
* Q3 Which second tool or domain validates the capability abstraction (stage D).
* Q4 Knowledge owners per program / team for shared lessons.
* Q5 Background budgets (runs, model tokens, hours) and which sources research may contact (data leaving).

## 6. Built with this review (9 Dec 2026)

* `champion/engineering/context.py`: context vocabulary and guard.
* Check history: owner, scope (personal only), context, capability, implementation; schema version guard;
  reads without write lock; one transaction per write. Model check records `solver: LS-DYNA`,
  `preprocessor: PyDyna`, capability `model_check`, implementation `pydyna.run_model_script`.
* Tests `tests/memory/test_memory_checks_store.py` (concurrent writers, read-only reads, newer schema refused,
  owner / scope / context on storage and retrieval, context guard). Mutations: owner filter removed -> 1 fails;
  reads allowed to create -> 1 fails.
