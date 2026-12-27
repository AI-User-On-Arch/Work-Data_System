# Work Data — Overview

**What currently needs to be done** — a local-first, installable work-tracking template for
companies: work items with type, owner, due date, state machine, checklist, proof, recurrence and
history. One codebase plus per-company config, types, checklists, rules and generated demo data;
never a fork.

Suite: `Data_Website` = what the data says (reporting); `Company_Integration` = what was said,
promised and decided; **`Work_Data` = what needs doing now, in what state, with what proof**.
Decisions belong to Company Integration, the work that follows belongs here, reports about work
belong to Data Website from work events later.

## Status (2026-12-27)

First slice built standalone with **generated demo data only** — no live connectors.

- **Built:** schema + migrations (`0001`–`0020`, no `0004`; next `0021`), domain logic
  (`backend/app/work.py`), deterministic demo generator (8 people, 3 teams, 4 types, 50 items),
  FastAPI routes, local users/sessions/roles (`viewer`/`member`/`manager`/`admin`) with worker
  visibility scoping (`visibility.workers_see_all`, default false), Testing account impersonation
  (`WD_TEST_MODE`), item fields by type, photos on items/steps with photo/sign-off completion
  gates, Decision → work handoff + event export + browser-session deterministic query/AI planner,
  Ask AI preview/query-planner UI with STT and context import/prune, Workers/Teams/Schedule/Types/
  Assets/Audit/Context/Config admin pages, comments, notifications/digests, task splitting + AI
  proposals, tags/saved views/bulk edits/archive, PWA v2 offline queue + photo resize, TypeScript
  frontend with adaptive phone-first shell and light/dark themes, Docker Compose (PostgreSQL 17 +
  Node 22 `tsc` build), 236-test unittest suite (`make test`), 9 headless Chromium checks
  (`.opencode/checks.json`).
- **Planned (contracts in [`PLANNED.md`](PLANNED.md), not built):** remaining gaps such as shared
  views, tag admin, manager audit scope, per-step proof, testing admin controls, quiet hours,
  stored Ask history/charts/image understanding, machine-token provisioning, durable login rate
  limiting, config overwrite strategy.
- **Not built:** any live integration or sync with `Company_Integration` or `Data_Website`;
  external portal; money/transactions; reporting/charts.

Full status lives in [`Information.md`](Information.md).

## Docs

| File | What it covers |
|---|---|
| [`../README.md`](../README.md) | GitHub-facing overview, quick start, feature list |
| [`CONCEPT.md`](CONCEPT.md) | Product idea: problem, boundary, core object, state machine, recurrence |
| [`Information.md`](Information.md) | Built reference: data model, API, state machine, role matrix, status |
| [`UI.md`](UI.md) | Surface contract and visual rules (Dark warm default + clean light) |
| [`PLANNED.md`](PLANNED.md) | Not-built / in-progress contracts |
| [`INSTALL.md`](INSTALL.md) | Docker install, local dev, environment, generated data, tests |
| [`AGENT.md`](AGENT.md) | Ground rules for coding agents working on this repo |

## Quick start

Requires Docker + Compose v2 (local dev also Python 3.12+, Node 18+).

```sh
make install        # build + start app on :8010 (PostgreSQL :5433), migrate, seed demo data
make user ARGS="--email you@company.com --name 'Your Name' --role admin"
# open http://localhost:8010 — UI at /, JSON API under /api/*
make test           # backend unittest suite against the test database
```

Ports 8010/5433 keep Work Data beside a running Company Integration (8000/5432). See
[`INSTALL.md`](INSTALL.md) for the test account, env vars and backups.
