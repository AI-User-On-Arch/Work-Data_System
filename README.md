# Work Data

A local-first, installable work-tracking template for companies: work items with a
type/template, owner, team and lead, due dates, a state machine, checklist, proof,
photos, custom fields, recurrence and history. Config, types, checklists and rules
are per-company data — one codebase, never a fork. Phone-first for field workers,
first-class on desktop for management. Third product beside `Data_Website`
(reporting) and `Company_Integration` (decisions and commitments).

## Key features

- Local accounts with roles `viewer`, `member`, `manager`, `admin`; testing
  account impersonation (`WD_TEST_MODE`, `/api/test/*`); worker visibility
  scoping (`visibility.workers_see_all`, default off).
- Adaptive shell: phone-first header + account sheet + bottom tabs, desktop
  sidebar groups (AI / WORK / PEOPLE / OPERATIONS / ADMIN); dark warm default
  (Look B) with clean light (Look A) in Settings.
- Work types with checklists, custom fields, photo-required and sign-off gates;
  completion rules enforced by the state machine and recorded in item history.
- Tasks across teams: team queue, starts work, team leads and claim task, task
  splitting into parts with optional local-AI part proposals.
- Photos on items/steps, offline photo queue with client-side image resize;
  PWA v2 network-first service worker and offline action queue.
- Comments, in-app notifications with digest/escalation jobs and optional
  SMTP/webhook delivery.
- Assets and locations with filters and printable QR labels.
- Tags, per-user saved views, bulk owner/team/due/tag edits, archive/unarchive.
- Admin: users, people/teams, work types, schedule/rules, config export/import,
  imported context page/delete, append-only audit log.
- Deterministic generated demo data (8 people, 3 teams, 4 types, 50 items) and
  a documented state machine.
- Company Integration surfaces: Decision → work handoff snapshots, read-only
  `work-data.events` export, deterministic query routes (`/api/query/*`, browser
  sessions or service token), AI query planner, Ask AI/STT with context import.
- Full details and status: [`docs/Information.md`](docs/Information.md); queued
  work: [`docs/PLANNED.md`](docs/PLANNED.md).

## Quick start

Requires Docker + Compose v2 (local dev also Python 3.12+, Node 18+).

```sh
make install        # build + start app on :8010 (PostgreSQL :5433), migrate, seed demo data
# open http://localhost:8010
make test           # backend unittest suite (236 tests) against the test database
make lint           # Python lint (ruff) over backend, scripts and tests
```

Dev demo logins (development installs only — change in production):

| Account | Password | Role |
|---|---|---|
| `admin@example.com` | `admin1234` | admin |
| `manager@example.com` | `manager1234` | manager (linked Worker 2) |
| `worker1@example.com` … `worker8@example.com` | `worker1234` | member |
| `test@example.com` | `test1234` | viewer, tester |

Create a real admin with `make user ARGS="--email you@company.com --name 'Your Name' --role admin"`.
Local development:

```sh
make setup db-up migrate seed frontend dev
```

## Architecture

- **Backend:** Python 3.12+, FastAPI, psycopg 3, plain SQL migrations (`migrations/`).
- **Frontend:** vanilla TypeScript ES modules compiled by `tsc` into `frontend/dist`,
  no runtime framework.
- **Database:** PostgreSQL 17 (host port 5433 beside Company Integration's 5432;
  app on 8010 beside 8000).
- **Deploy:** Docker Compose (multi-stage image: Node 22 frontend build + Python
  app); persistent volume and `data/` hold attachments and backups.
- **Testing:** unittest suite (`make test`, 236 tests), 9 headless Chromium
  screenshot checks in `.opencode/checks.json`.

## Documentation

| File | What it covers |
|---|---|
| [`docs/OVERVIEW.md`](docs/OVERVIEW.md) | Overview: suite, status snapshot, docs table, quick start |
| [`docs/CONCEPT.md`](docs/CONCEPT.md) | Product idea: problem, boundary, core object, state machine, recurrence |
| [`docs/Information.md`](docs/Information.md) | Built reference: data model, API, state machine, role matrix, status |
| [`docs/UI.md`](docs/UI.md) | Surface contract and visual rules (Look B default, Look A light) |
| [`docs/PLANNED.md`](docs/PLANNED.md) | Not-built / partial work and remaining gaps |
| [`docs/INSTALL.md`](docs/INSTALL.md) | Docker install, local dev, environment, generated data, tests |
| [`docs/AGENT.md`](docs/AGENT.md) | Ground rules for coding agents working on this repo |

Work that is queued or still partial is tracked in [`docs/PLANNED.md`](docs/PLANNED.md).

## Security note

Dev default passwords and local `.env` secrets (generated or set during install)
are for development only — never commit `.env` or `data/`, and change all
credentials before any shared or production deployment. Work Data uses local
accounts only; there is no SSO/OIDC yet. The API is the security boundary; UI
hiding is UX only.
