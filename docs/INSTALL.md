# INSTALL.md

How to run **Work Data** locally or install it for a company. Requires Docker + Compose v2; for
development also Python 3.12+ and Node 18+.

## Ports

App **8010**, PostgreSQL host port **5433** (inside Docker 5432), so Work Data can run beside a
Company Integration on 8000/5432. UI at `http://localhost:8010/`, JSON API under `/api/*`.

## Docker install

```sh
make install   # build + start db + app, apply migrations, seed demo data if the DB is empty
# open http://localhost:8010
```

`make install` runs `scripts/install.sh`: `docker compose up -d --build --wait` (PostgreSQL 17 +
app image with the Node 22 `tsc` frontend build), waits for `GET /api/health`, then seeds generated
demo data when the database is empty. The app serves the UI at `/` and the JSON API under `/api/*`.

## First admin

Every page and API route except `GET /api/health` and the public auth routes (login, logout) needs
a session, so create the first admin before opening the app:

```sh
make user ARGS="--email you@company.com --name 'Your Name' --role admin"
# or: .venv/bin/python scripts/create_user.py --email you@company.com --name 'Your Name' --role admin
```

- Roles `admin`, `member`, `viewer` (default `member`). Without `--password` (or `WD_PASSWORD`),
  `scripts/create_user.py` generates a strong password and prints it **once**; own passwords are
  8–72 bytes. `--reset-password` generates a new password, prints it once and revokes sessions.
  `--tester` sets `users.is_tester = true` (admin-only flag, default false).
- No default, demo or committed credentials: `make seed` creates people only, never logins;
  passwords are stored as scrypt hashes. Further users: admin at `#/admin/users`.

## Testing account (built)

Set `WD_TEST_MODE=true` in `.env` (compose passes it; default `false` → every `/api/test/*` returns
404), create the tester with
`scripts/create_user.py --email test@example.com --name Test --role viewer --tester`, sign in as
`test@example.com`, pick an active user in the account sheet or Settings → **Testing — Switch
user**, and return via the banner **"Testing as <name> (<role>) — Return to Test"**. The switch is
stored in `sessions.impersonate_user_id`; actions and events record the target user. The admin UI
for granting the tester flag is not built (`--tester` or DB only).

## Operations

```sh
make up                # build and run in Docker
make down              # stop services (data volume kept)
make logs              # follow app logs
make upgrade           # backup, rebuild, migrate, restart (APP_URL health check)
make backup            # pg_dump backup + attachments archive into data/backups/
make restore ARGS="<dump> --yes"
make export-events ARGS="--since-seq 0 --out data/exports/events.json"   # work-data.events v1
```

`make export-events` runs `scripts/export_events.py` in the app container and writes the
`work-data.events` v1 document ordered by `seq` (`--since-seq N` cursor, default 0; safe to re-run
because each event carries `dedupe_key: work_data:<event id>`). `GET /api/export/events` serves the
same document to an admin session or the optional `WD_EXPORT_TOKEN` service token. Event export and
handoff are built contracts — see [`Information.md`](Information.md).

## Local development

```sh
make setup               # create .venv and install requirements-dev.txt
make db-up               # start PostgreSQL only on localhost:5433
make migrate             # apply pending migrations
make seed                # generate deterministic demo data
make frontend            # npm install (first time) + tsc build into frontend/dist
make dev                 # uvicorn --reload on :8010, serves built frontend
make test                # 161-test unittest suite against work_data_test on :5433
make lint                # ruff over backend, scripts and tests
```

`/` serves `frontend/index.html` with `frontend/dist` JS and `styles.css`; build it with
`make frontend` first. Without `frontend/dist/main.js`, `GET /` returns HTTP 503 with a JSON hint
(`frontend not built; run 'make frontend'`).

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql://work:work@localhost:5433/work_data` | App database |
| `TEST_DATABASE_URL` | `postgresql://work:work@localhost:5433/work_data_test` | Tests |
| `COMPANY_CONFIG` | — | Path to optional `company.json` overriding `config/default.json` |
| `APP_URL` | `http://localhost:8010` | Install/upgrade health checks + login Origin check |
| `WD_COOKIE_SECURE` | `false` | `true` behind HTTPS so `wd_session` carries `Secure` |
| `SESSION_TTL_HOURS` | `168` | Login session lifetime (7 days) |
| `WD_TEST_MODE` | `false` | Testing-account gate: `false` → `/api/test/*` 404 and `/api/config` `test_mode: false`; `true` enables them for `users.is_tester` users. Passed by `docker-compose.yml` from `.env`; keep `false` in production |
| `WD_EXPORT_TOKEN` | — | Optional read-only service token for `GET /api/export/events` (`Authorization: Bearer <token>`; unset = token route disabled); never in config files, logs or browser |
| `ATTACHMENTS_DIR` | `./data/attachments` | Local directory for uploaded photo files, created on first use (Docker `/app/data/attachments`) |

Ask AI / voice env vars (`WD_AI_*`, `WD_STT_*`) are planned; see [`PLANNED.md`](PLANNED.md).

`config/company.json` (or `COMPANY_CONFIG`) overrides company identity — see `config/default.json`,
default name `Company`, slug `company` (suite placeholder, also returned by `/api/config`). Other
companies use `Company 1` / `company1`, `Company 2` / `company2`, … (never invented names); one
company per install: `{"company": {"name": "Company 1", "slug": "company1"}}`.

## Attachments storage and backup (built)

Uploaded photos live on local disk in `ATTACHMENTS_DIR` (default `./data/attachments`). In Docker,
`docker-compose.yml` bind-mounts host `./data/attachments` at `/app/data/attachments` with
`ATTACHMENTS_DIR=/app/data/attachments`, so files survive `make up`/`make down`. Limits: images only
(jpeg/png/webp/gif via declared type + magic bytes), **10 MB** per file, **10 photos per item**.
Uploads are never stored outside this directory (no external storage, no public URLs).

**Backup/restore:** `scripts/backup.sh` dumps PostgreSQL (`work-data-<stamp>.dump`) and archives
`ATTACHMENTS_DIR` beside it as `attachments-<stamp>.tar.gz` (sha256 recorded; `--keep` prunes both
together). `scripts/restore.sh` restores the dump and, when `attachments-<stamp>.tar.gz` sits next
to it, verifies the checksum and restores the files into `ATTACHMENTS_DIR` together; a missing
archive restores the database without files. Keep a dump and its attachments archive together.

## Generated data

First slice uses generated demo data only — no connectors. `make seed` creates people, never local
users or passwords; create the first admin with `scripts/create_user.py`.

```sh
make seed                                  # seed if empty (today = today)
.venv/bin/python scripts/seed_demo.py --today 2026-12-23   # fixed date
.venv/bin/python scripts/seed_demo.py --reset              # wipe + regenerate
```

Demo data follows the suite identity rule: 8 people **User 1** … **User 8**
(`user1@example.com` … `user8@example.com`) with domain titles (Site Manager, Maintenance Lead,
two Technicians, Compliance Officer, Warehouse Supervisor, Electrician, Facilities), 4 work types
(Inspection, Maintenance, Task, Permit check), about 50 items across all states and 3 recurring
rules. The weekly fire-exit check and Van 12 check are already due to spawn, so **Run schedule** on
the Schedule page immediately shows new items.

## Database

Migrations are plain SQL files `migrations/NNNN_name.sql` applied in order by `scripts/migrate.py`
using the advisory-locked runner in `backend/app/db.py`: `0001_init`, `0002_identity`,
`0003_attachments`, `0005_fields` (no `0004`), `0006_handoff`, `0007_impersonation`, `0008_teams`,
`0009_people_title_null`, `0010_manager_role`. Test database `work_data_test` is created on first
init of the volume (`docker/initdb/01-test-db.sql`). Reset everything (destructive, deletes the
volume):

```sh
docker compose down -v
```

## Troubleshooting

- **Port already in use:** change the host side of the port mapping in `docker-compose.yml` and
  set `APP_URL` accordingly.
- **`make test` skips DB tests:** PostgreSQL is not running on `localhost:5433`; run `make db-up`.
- **`work_data_test` missing:** `docker compose exec db createdb -U work work_data_test`.
- **Frontend 503:** no built `frontend/dist/main.js`; run `make frontend` (the Docker image builds
  it; locally `make dev` serves `frontend/dist` after `make frontend`).

Planned slices (Ask AI/voice, query layer, task splitting, PWA/offline, wider Teams/manager
permissions, etc.) are listed with contracts in [`PLANNED.md`](PLANNED.md).
