# Track T5 - Skills

Branch `track/skills`, package `champion/skills/`, tests `tests/skills/`. Status: can start now (M0 done).

## Goal
Skills framework (former L1) that the other tracks write their skills on: instructions and code snippets loaded on demand by the agents named in the skill. Skills never run anything themselves.

## Sub-steps
- [ ] T5.1 Framework: skill folder (`skill.yaml`, `instructions.md`, optional `snippets/`, `helpers.py`), registry, `list_skills` and `load_skill` offered only to the named specialists. Verify: a test skill is listed and loaded by its agent only.
- [ ] T5.2 Checks: `champion skills list` and `champion skills check` (format, names, snippets compile).
- [ ] T5.3 First skills: `cae.crash_loadcase` (from mChampion), `linux.disk_analysis`.
- [ ] T5.4 Authoring guide `docs/skills.md` for the other tracks.

## Decisions
* 9 Dec 2026 (user, platform review docs/platform-architecture.md): a skill is not a stored script. A skill may
  coordinate several scripts, tools, specialists and decisions, and has: stable id, version, description,
  applicability (context dimensions), dependencies, source experience references (check-history / record ids),
  test cases, validation evidence, approval status, owner, rollback information. Self-proposed skills (repeated
  verified workflows -> proposal -> generated tests -> isolated validation -> approval -> activation) are
  platform Stages C and F; activation always needs an authorized user. Skills depend on Memory (experience
  records) and on Platform (capability ids, context vocabulary `champion/engineering/context.py`).
* Adding `list_skills` / `load_skill` to agents and the `champion skills` command touch shared files: expected core requests for T5.1 and T5.2.

* 10 Dec 2026 (user, API Experience Learning, platform section 10): Skills build on the existing script
  libraries (PyDyna `templates.py`) and reference API Experience records by id; no second script library or
  skill registry. Promotion = proposal -> generated regression tests -> isolated validation -> approval.

## Core requests (CR)
None yet.

## Findings and live checks
None yet.
