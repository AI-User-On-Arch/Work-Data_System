# Work Data

**What currently needs to be done** — a local-first, installable work-tracking template for
companies: work items with type, owner, due date, state machine, checklist, proof, recurrence and
history. One codebase plus per-company config, types, checklists, rules and generated demo data;
never a fork.

Suite: `Data_Website` = what the data says (reporting); `Company_Integration` = what was said,
promised and decided; **`Work_Data` = what needs doing now, in what state, with what proof**.
Decisions belong to Company Integration, the work that follows belongs here, reports about work
belong to Data Website from work events later.

## Status (2026-12-26)

First slice built standalone with **generated demo data only** — no live connectors.

- **Built:** schema + migrations (`0001_init`, `0002_identity`, `0003_attachments`, `0005_fields`,
  `0006_handoff`, `0007_impersonation`, `0008_teams`, `0009_people_title_null`,
  `0010_manager_role`), domain logic (`backend/app/work.py`), deterministic demo generator, FastAPI
  routes, local users/sessions/roles (`viewer`/`member`/`manager`/`admin`), Testing account
  impersonation (`WD_TEST_MODE`), item fields by type, photos on items/steps, Decision → work
  handoff + event export, Workers/Teams views, TypeScript frontend with adaptive phone-first shell
  (phone header + bottom tabs below 900px, sidebar at ≥900px) and light/dark themes, Docker Compose
  (PostgreSQL 17 + Node 22 `tsc` build), 161-test unittest suite (`make test`), 9 headless Chromium
  checks (`.opencode/checks.json`).
- **Planned (contracts in [`docs/PLANNED.md`](docs/PLANNED.md), not built):** Ask AI/voice + context
  import, deterministic query layer, task splitting, PWA/offline capture, notifications, comments,
  proof/verifier rules, assets/locations, tags/bulk/archive, config export/import, audit log, login
  rate limiting, wider manager/Teams follow-ups.
- **Not built:** any live integration or sync with `Company_Integration` or `Data_Website`;
  external portal; money/transactions; reporting/charts.

Full status lives in [`docs/Information.md`](docs/Information.md).

## Docs

| File | What it covers |
|---|---|
| [`docs/CONCEPT.md`](docs/CONCEPT.md) | Product idea: problem, boundary, core object, state machine, recurrence |
| [`docs/Information.md`](docs/Information.md) | Built reference: data model, API, state machine, role matrix, status |
| [`docs/UI.md`](docs/UI.md) | Surface contract and visual rules (Dark warm default + clean light) |
| [`docs/PLANNED.md`](docs/PLANNED.md) | Not-built / in-progress contracts |
| [`docs/INSTALL.md`](docs/INSTALL.md) | Docker install, local dev, environment, generated data, tests |
| [`docs/AGENT.md`](docs/AGENT.md) | Ground rules for coding agents working on this repo |

## Quick start

Requires Docker + Compose v2 (local dev also Python 3.12+, Node 18+).

```sh
make install        # build + start app on :8010 (PostgreSQL :5433), migrate, seed demo data
make user ARGS="--email you@company.com --name 'Your Name' --role admin"
# open http://localhost:8010 — UI at /, JSON API under /api/*
make test           # backend unittest suite against the test database
```

Ports 8010/5433 keep Work Data beside a running Company Integration (8000/5432). See
[`docs/INSTALL.md`](docs/INSTALL.md) for the test account, env vars and backups.
