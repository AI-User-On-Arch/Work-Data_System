# Information.md

Reference for **Work Data**: built architecture, data model, API, state
machine, events, rules and verified status. New to the product? Read
[`CONCEPT.md`](CONCEPT.md) first; surfaces are in [`UI.md`](UI.md); setup in
[`INSTALL.md`](INSTALL.md).

**Scope:** this file documents only what is **built** (as of 2026-12-27).
Every NOT BUILT or PARTIAL item — shared views, tag admin, wider audit
visibility, testing admin controls, per-step proof and the leftovers listed in
[`PLANNED.md`](PLANNED.md) — lives there with its contract.

## Stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12+, FastAPI, psycopg 3 (autocommit + explicit transactions) |
| Frontend | TypeScript (vanilla DOM, ES modules), `tsc` build into `frontend/dist`, no runtime framework |
| Database | PostgreSQL 17 |
| Deploy | Docker Compose, one stack per company; bind `:8010` (HTTP) and `:5433` (PostgreSQL) to sit beside a running Company Integration. Multi-stage image: Node 22 builds the frontend, Python serves UI + API. |
| Config | `config/default.json` (company name `Company`, slug `company`) merged with optional `config/company.json` (`COMPANY_CONFIG` env overrides path) |

Phase 1 runs standalone: no connectors to `Company_Integration` or
`Data_Website`; testing uses deterministic generated demo data.

## Layout

```
backend/app/
  main.py        FastAPI app factory (create_app) + routes + static frontend
  work.py        domain logic: types, items, state machine, steps, overview,
                 recurrence, attachments, fields, handoff, teams/people
  demo.py        deterministic generated demo data (people, types, items, rules)
  db.py          PostgreSQL connection + migration runner
  config.py      company config loader
  auth.py        scrypt hashing, sessions, roles, impersonation resolver
  ids.py         stable_id / new_id
  version.py     app version
migrations/      NNNN_name.sql applied once in order (0001..0020; no 0004)
config/          default.json (+ optional company.json)
docker/initdb/   first-init SQL creating work_data_test
frontend/        TypeScript source (src/), index.html, styles.css, dist/
docs/            this documentation set (PLANNED.md = not-built items)
scripts/         migrate, seed, install/upgrade/backup/restore, test runner,
                 create_user, export events
tests/           unittest suite (236 tests; make test)
Dockerfile       multi-stage image: Node 22 tsc frontend build + Python backend
docker-compose.yml  db (PostgreSQL 17, host :5433) + app (host :8010)
Makefile         install/up/dev/db/frontend/migrate/seed/test/lint/backup/restore
```

## Data model

Migrations applied in order: `0001_init.sql`, `0002_identity.sql`,
`0003_attachments.sql`, `0005_fields.sql`, `0006_handoff.sql`,
`0007_impersonation.sql`, `0008_teams.sql`, `0009_people_title_null.sql`,
`0010_manager_role.sql`, `0011_context.sql`, `0012_multi_user_person.sql`,
`0013_comments.sql`, `0014_notifications.sql`, `0015_split.sql`,
`0016_audit.sql`, `0017_signoff.sql`, `0018_assets.sql`,
`0019_tags_views.sql`, `0020_archive.sql`. No `0004` exists; numbers stay
fixed (next migration is `0021`).

| Table | Holds |
|---|---|
| `people` | Work roster: `id`, `name`, `title` (nullable, `0009`), `email` (nullable), `active`, `team_id` (nullable FK → `teams.id`, one team per person). Rows are never deleted (items, events and users reference them); admins deactivate instead. Demo: `Worker 1` … `Worker 8`, `worker1@example.com` … `worker8@example.com` with titles. |
| `teams` (`0008`) | `id`, `name` (unique, trimmed, 1–100 chars), `lead_id` (nullable FK → `people.id`), `active` (boolean), `created_at`. One level for v1; members are `people.team_id`; rows are never deleted (deactivate with `active:false`). |
| `work_types` | `id`, `name` (unique), `description`, `default_checklist` (JSON array of labels), `default_recurrence_days` (nullable positive int), `require_photo` (boolean, default `false`), `fields` (JSONB array of custom field definitions, default `[]`). Per-company config as data. |
| `work_items` | Core record: `type_id`, `title`, `subject`, `details`, `owner_id`, `priority` (`low\|normal\|high`), `state` (`open\|in_progress\|blocked\|done\|cancelled`), `due_on` (date, nullable), `created_at`, `created_by`, `started_at`, `completed_at`, `completed_by`, `proof_note`, `blocked_reason`, `recurrence_id`, `updated_at`; fields: `field_defs` (JSONB snapshot of type fields at creation), `field_values` (JSONB object keyed by field key); handoff: `source_product`, `source_kind`, `source_id`, `source_title`, `decided_by`, `decided_at` (timestamptz), `source_url`, `context_snapshot` (all nullable; unique partial index `(source_product, source_kind, source_id) WHERE source_id IS NOT NULL`); teams: `team_id` (nullable FK → `teams.id`, team queue owner; `owner_id` stays the optional person owner); archive: `archived_at` (nullable timestamptz, `0020`; only done/cancelled items can be archived). |
| `checklist_steps` | Ordered steps per item: `item_id`, `position`, `label`, `done`, `done_at`, `done_by`. Cascade-deleted with the item. |
| `recurrence_rules` | `type_id`, `title`, `subject`, `details`, `owner_id`, `checklist` (JSON), `interval_days`, `next_due_on`, `active`, `last_spawned_on`. |
| `item_events` | Immutable history: `seq`, `id`, `item_id`, `at`, `actor_id`, `actor_label`, `action`, `detail` (JSONB). |
| `users` | Local login: `id`, `email` (trimmed, lowercased, unique), `name` (1–100 chars), `password_hash` (scrypt), `role` (`admin\|member\|viewer\|manager`), `active`, `person_id` (nullable link to `people.id`; multiple logins may link one person), `created_at`, `updated_at`, `is_tester` (boolean, default `false`; `0007`). |
| `sessions` | `id`, `user_id` → `users.id`, `token_hash` (SHA-256 hex of cookie token, unique), `created_at`, `expires_at`, `impersonate_user_id` (nullable FK → `users.id` `ON DELETE SET NULL`; Test-account switch trace). No raw token stored. |
| `attachments` (`0003`) | `id`, `item_id` → `work_items.id` (cascade), `step_id` → `checklist_steps.id` (nullable), `filename` (original client name, display only), `stored_name` (random server name, never returned by the API), `mime` (`image/jpeg\|image/png\|image/webp\|image/gif`), `size_bytes`, `sha256` (hex), `caption` (nullable, ≤200 chars), `uploaded_by` → `users.id`, `created_at`. |
| `item_comments` (`0013`) | `id`, `item_id` → `work_items.id` (cascade), `author_id` → `users.id` (nullable, `SET NULL`), `author_label` snapshot, `body` (1–2000), `created_at`. Separate from `item_events`/export. |
| `tags` (`0019`) | `id`, `name` (unique lowercase 1–24 chars), `created_at`. Created on demand from item tags. |
| `work_item_tags` (`0019`) | `item_id` → `work_items.id` (cascade), `tag_id` → `tags.id` (cascade); PK both; max 10 tags per item. |
| `saved_views` (`0019`) | `id`, `user_id` → `users.id` (cascade), `name` (1–60 chars, unique per user), `query_params` (JSONB), `created_at`; max 20 per user. |
| `notifications` (`0014`) | `id`, `user_id` → `users.id` (cascade), `kind` (`due_soon\|overdue\|blocked\|assigned\|comment\|digest`), `title`, `body`, `link` (hash route), `read_at`, `created_at`, `dedupe_key` (unique per user). Plus `notification_config` (single row: `overdue_after_days`, `repeat_every_days`, `stop_on_done`, `webhook_url`), `notification_prefs` (`email_enabled`, `digest_enabled`), `notification_escalations` (`item_id`, `rule`, `last_notified_on`, `notify_count`). |

Indexes cover item state/due, owner, team, type, recurrence, steps by item,
events by item/time, and duplicate handoff sources.

## Built overview

### Identity, sessions, roles (built)

- **Accounts:** local users; optional `person_id` links a user to one `people`
  row. **Roles:** `viewer`, `member`, `admin`, plus `manager` (`0010`).
  `manager` does member work actions (create items, attachments, schedule run)
  plus manages people/teams, assets, work types and recurrence rules; admin-only
  stays users, config export/import, context delete and the audit log. Member
  reads are scoped by the visibility switch (see Worker visibility scoping). Companies can run with `admin` acting as manager
  — no separate `manager` role needed; a team lead is commonly an `admin`
  account linked to a worker person (does work + manages the team); the
  optional `manager` role stays for non-admin desktop managers. Default dev
  accounts: `admin@example.com` (admin), `worker1@example.com`…
  `worker8@example.com` (member, linked Worker 1…8, dev password `worker1234`),
  `manager@example.com` (admin linked to Worker 2), `test@example.com` (tester),
  `check-member@example.com` (member). Role is read from the `users` row on every
  request, so changes apply immediately; the API is the security boundary.
- **Passwords:** 8–72 UTF-8 bytes, stored with stdlib `hashlib.scrypt`
  (N=2^14, r=8, p=1, dklen=32) and a random 16-byte salt in the format
  `scrypt$N$r$p$<salt-b64>$<digest-b64>`, verified in constant time. No
  self-registration; accounts are created by CLI (`scripts/create_user.py`)
  or by an admin. Generated passwords are shown once and never stored/logged
  in plain text.
- **Sessions:** `POST /api/auth/login` issues a random token
  (`secrets.token_urlsafe(32)`) stored only as its SHA-256 hash; the raw token
  is the `wd_session` cookie (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure`
  on HTTPS or `WD_COOKIE_SECURE=true`). Lifetime 7 days absolute
  (`SESSION_TTL_HOURS=168`); expired sessions are rejected and deleted.
  Logout deletes the session row and clears the cookie.
- **CSRF:** state-changing requests must be JSON (`Content-Type:
  application/json`) and an `Origin` header, when present, must match the app
  origin (else 403). The upload route `POST /api/items/{id}/attachments`
  accepts `multipart/form-data` instead (JSON content type there → 400); the
  Origin check still applies and no other route accepts multipart.
- **Auth responses:** every `/api/*` route except `GET /api/health`,
  `POST /api/auth/login` and `POST /api/auth/logout` requires a valid session
  (401 `{"detail": "not authenticated"}`). Disabled accounts get 403
  `account disabled`. Failed login returns the generic 401
  `Invalid email or password`. Failed logins are limited in memory per
  normalized email + `request.client.host`: after 5 failures in 15 minutes
  (`WD_LOGIN_MAX_FAILS` / `WD_LOGIN_WINDOW_S`) login returns 429
  `{"detail": "Too many login attempts — try again later"}` with `Retry-After`
  before the password check; success clears the counter, the window expires,
  and state resets on restart (reverse proxy adds durable protection).
  Changing/resetting a password or deactivating
  a user revokes that user's sessions; a self password change signs the user
  out everywhere.
- **Attribution:** the acting user comes only from the session; client-sent
  `actor_id`/`actor_label` are ignored. Human actions record the user's
  `person_id` (or null) in `item_events.actor_id` and their `name` in
  `actor_label`; item `created_by`/`completed_by` and `steps.done_by` store the
  `person_id`. Automatic actions use `actor_id = null` and `actor_label`
  `System` or `Schedule`.
- **Admin guardrails:** an admin cannot change their own role or deactivate
  themselves; the last active admin cannot be demoted or deactivated (409,
  with active-admin rows locked); duplicate email 400/409; no delete route.

### Role matrix (built)

`member` reads are limited to the worker-visible set when
`visibility.workers_see_all` is `false` (default); `viewer`, `manager` and
`admin` read all work. Writes keep team rules (see Worker visibility scoping).

| Action | viewer | member | manager | admin |
|---|---|---|---|---|
| Read Now, All work, item detail, history, Types, Schedule, people/teams lists | yes | yes (visible set) | yes | yes |
| Create work items | no | yes | yes | yes |
| Edit items (assignment/due/priority/fields/team), transitions, checklist steps | no | yes (team rules) | yes | yes |
| Tags on items, own saved views, bulk owner/team/due/tag edits, archive/unarchive | read tags; own views | tags/bulk/archive per team rules; own views | yes | yes |
| Add/remove attachments | no | yes | yes | yes |
| Run schedule (`POST /api/recurrences/run`) | no | yes | yes | yes |
| Create/edit types and recurrence rules | no | no | yes | yes |
| Manage people (`POST/PATCH /api/admin/people`) | no | no | yes | yes |
| Manage teams (`POST/PATCH /api/admin/teams`) | no | no | yes | yes |
| Manage users (`/api/admin/users*`), config export/import, context delete, audit | no | no | no | yes |
| Switch user (testers with `is_tester` + `WD_TEST_MODE=true` only) | yes | yes | yes | yes |

### Worker visibility scoping (built)

- **Switch:** `visibility.workers_see_all` in config (`config/default.json`
  default `false`; company override; env `WD_WORKERS_SEE_ALL` or
  `WD_VISIBILITY_WORKERS_SEE_ALL` overrides); `GET /api/config` reports
  `workers_see_all`. When `true`, members read all work as before. `viewer`,
  `manager` and `admin` always read all work.
- **Rule:** a `member` sees/reads only items they own (`owner_id` = their
  linked person), items owned by their team (`team_id` = their
  `people.team_id`, including team-queue items with `owner_id` null), and items
  they created (`created_by` = their person). Teamless members see own +
  created; an unlinked member sees none. Created-by items owned by another team
  are visible read-only (writes still follow team rules). Enforced server-side;
  UI hiding is UX only.
- **API scope:** `GET /api/items` lists/counts intersect the visible set
  (`owner_id`/`team_id` filters only narrow), `GET /api/items/{id}` out of
  scope → 404, `GET /api/overview` counts/buckets scoped,
  `GET /api/attachments/{id}/file` checks item visibility, browser-session
  `/api/query/items`, `/{id}`, ask and events scoped for members (machine token
  unchanged, sees all), `GET /api/admin/people` returns only own
  team/teammates with scoped counts and `GET /api/admin/teams` only own team;
  `GET /api/people` stays readable for filters; saved views stay per-user and
  scoped; notifications stay own-only. Admin/audit routes and write team rules
  unchanged.
- **UI:** My work unchanged; All work/Now team filter and Team queue show
  visible work and own team only; Workers/Teams show own team/teammates;
  out-of-scope links show "Work item not found". Member hints read “Showing
  your work and your team's work.” / “Showing your team and teammates.” /
  “Showing your team.” / “Showing your work.” (teamless).

### Testing account / impersonation (built)

- **Gate:** `WD_TEST_MODE` (env or company config, default `false`). When off,
  every `/api/test/*` route returns **404** and the UI switch controls are
  absent; `GET /api/config` exposes `test_mode`.
- **Tester flag:** `users.is_tester` (default `false`), set only via
  `scripts/create_user.py --tester` (or DB). First account:
  `test@example.com`, name `Test`, role `viewer`, `is_tester = true`. It grants
  no permissions itself; while switched the effective user's role applies.
- **Effective user:** each request resolves the effective user from the
  session — if `sessions.impersonate_user_id` points at an active user, that
  target is the effective user (role, permissions, `person_id`, attribution);
  otherwise the session owner. A missing/inactive target is ignored.
  `/api/auth/me` returns the effective user plus `is_tester` (of the session
  owner) and `impersonating: {id, name, email, role} | null`.
- **Switch/return:** `POST /api/test/switch {user_id}` (active target required)
  sets `sessions.impersonate_user_id` on the current session; `POST
  /api/test/return` clears it. `GET /api/test/users` lists active users
  `{id, name, email, role}` for the picker. Non-tester or mode off → 404.
- **UI:** persistent banner "Testing as <name> (<role>) — Return to Test" and
  Settings → **Testing** switch-user list, shown only for the Test account
  itself (not while impersonating); phone account sheet carries WORK/ADMIN links.
- Password changes while switched target the effective user; no nested
  impersonation; admin UI for `is_tester` is not built.

### Event export and Decision → work handoff (built)

- **Event export:** `GET /api/export/events?since_seq=0&limit=500` returns the
  read-only `work-data.events` v1 stream (`seq` ascending, limit max 1000),
  callable with an admin session or a read-only service token
  (`export.service_token` in company config or `WD_EXPORT_TOKEN` env, env
  wins; bearer token never grants other routes). `make export-events` wraps
  it. See "Event export contract" in the next part.
- **Handoff:** `POST /api/items` accepts an optional `handoff` object (member/
  admin) with `source_product` (`company_integration`), `source_kind`
  (`decision|commitment`), `source_id`, optional `source_title`, `decided_by`,
  `decided_at`, `source_url`, `context_snapshot`. Creates `created` event with
  origin/source detail; the same source cannot be handed off twice (409 naming
  the existing item). Item detail shows the "Why this work" card. Handoff is
  explicit API-only (no automatic handoff, no separate approval screen).

### Teams and Workers (built)

- `0008_teams.sql` adds `teams`, `people.team_id`, `work_items.team_id`;
  `0009` makes `people.title` nullable; `0010` adds the `manager` role.
- People management (`#/workers`) and Teams management (`#/teams`) are built:
  `GET/POST/PATCH /api/admin/people` (read any role, mutate admin/manager) and
  `GET/POST/PATCH /api/admin/teams` (read any role, mutate admin/manager).
  People list includes team fields and `linked_user_id`; teams list includes
  `lead_id`, `lead_name`, `active`, `created_at`, `member_count`,
  `open_count`, `overdue_count`. `PATCH` on a team with `member_ids` replaces
  the roster (listed people move in, unlisted members leave); `lead_id: null`
  clears the lead; no delete routes (deactivate with `active:false`).
- Items accept `team_id`; `GET /api/items` accepts `team_id` and `queue=team`
  (items with `team_id` set and `owner_id` null); `GET /api/overview` accepts
  `team_id`; item JSON includes `team_id` and `team_name`; `GET /api/people`
  includes `team_id`/`team_name`; `GET /api/admin/teams` reports counts.
- UI: `#/workers` and `#/teams` pages (all roles view; Workers edit by admin,
  Teams edit by admin/manager), Owner + Team filters ("My team", each team,
  "Team queue"), team chip on cards, New work Team + optional person. Team-owned
  unowned items show **Claim task** on Item detail (PATCH `owner_id` to the
  linked person; lead/team-member rules, admin/manager allowed); Teams cards
  link **Team queue** (`queue=team`).
- Team-owned item actions: `PATCH /api/items/{id}`,
  `POST /api/items/{id}/transition` and
  `POST /api/items/{id}/steps/{step_id}` enforce the team lead rule for
  `member` actors. If the item's team has an active `lead_id` (the lead person
  is active), only that lead may act; with no active lead, any active person
  whose `people.team_id` is the team may act. Non-lead team members, inactive
  people, teamless workers and unlinked members get 403 with a clear `detail`.
  `admin` and `manager` always pass; items without `team_id` keep existing
  member permissions. Inactive leads fall back to active team members.
- Planned follow-ups (shared views, tag admin, hierarchy) are in
  [`PLANNED.md`](PLANNED.md).

### Deterministic query layer (built)

- Read-only `GET /api/query/items`, `GET /api/query/items/{id}` and
  `GET /api/query/events` are available to any signed-in browser session or the
  read-only service token (`WD_EXPORT_TOKEN` env wins over
  `export.service_token`; wrong/missing token 401). Browser sessions for
  `member` are scoped to the worker-visible set (see Worker visibility
  scoping); `viewer`/`manager`/`admin` and the service token read all work.
- Items filter (AND): `state` (comma or repeated), `type`/`owner`/`team`
  (also `type_id`/`owner_id`/`team_id`), `due_before`, `due_after`,
  `completed_before`, `completed_after` (inclusive date bounds; completed
  compared by UTC date), `overdue` (`true/false`; open states due before
  today), `blocked` (`true/false`; state `blocked`), `handoff_source_id`
  (`= source_id`), `q` (title/subject/details ILIKE), `limit` (default 50,
  max 200), `offset`. Unknown `team` or invalid values → 400. Response
  `{items,total,limit,offset}`; order `due_on` asc nulls last, `created_at`
  desc, `id` asc. Summaries carry id/title/type/state/owner/team/priority/
  dates/completed_by_name/proof_note/recurrence_id and handoff source refs.
  Also filters `tag` (one/more names) and `archived` (`true/false`; default
  excludes archived).
- `GET /api/query/items/{id}` returns the full item with `steps`, `fields`,
  `attachments` metadata and `events` in export shape (newest first; 404
  unknown). `GET /api/query/events` returns the same `work-data.events` v1
  document as `/api/export/events` (default 0/500, max 1000). The AI query
  planner `POST /api/query/ask {question}` (any signed-in session or service
  token, member-scoped, local `ai` required) asks the model for a filter plan,
  executes only deterministic queries over items/events, and returns `answer`,
  `queries` and `citations` (404/not-found answer when no rows match; 503 when
  AI is off; rate-limited).

### Ask AI, context and voice/STT (built)

- `0011_context.sql` adds `context_items`; `scripts/import_context.py --file`
  (`make import-context FILE=...`) validates `work-data.context` v1 and upserts
  idempotently; `--prune` deletes rows of each `source_product` present in the
  file whose ids are absent from the file (same transaction), and `--dry-run`
  reports inserted/updated/would-prune counts without writing.
  `GET /api/context` (search `q`, pagination) and `GET /api/context/{id}` are
  read-only for any signed-in user; admins delete a row with
  `DELETE /api/admin/context/{id}` or the `#/admin/context` page.
- `POST /api/ask {question, conversation?, item_id?}` runs keyword retrieval
  over work items + `context_items` only: question tokens (stopwords removed,
  up to 12, OR terms) scored by title weight 3 / body weight 1 and sorted by
  score, and returns cited `sources` plus optional navigation `actions`. It is
  off until a local `ai` block (`provider: local`, loopback/private-LAN
  `base_url`; env `WD_AI_*` wins, keys env-only) is configured: `/api/config`
  reports `ask_enabled`, the Ask page opens in preview mode and `/api/ask`
  answers 503. `POST /api/stt` accepts webm/opus or wav ≤10 MB/≤60 s in memory
  (`WD_STT_*`, `stt_enabled`), never stored; in-memory limits 20 asks/min and
  10 clips/min per user.
- UI: Ask nav/route is always visible; when AI is on the page answers through
  `POST /api/query/ask` (older builds only: falls back to `/api/ask`), with
  Mic only when `stt_enabled`, `#/ask?item=:id`, default auto-question, 4-prompt
  limit + **New conversation**, scrollable thread and fixed composer; when AI
  is off it shows a labelled preview example and sends nothing. Read-only
  Context detail `#/context/:id`; admin Context page `#/admin/context`; no
  stored conversations.

### PWA / offline (built v1, verified)

- `GET /manifest.webmanifest`, `/sw.js`, `/icon.svg`: standalone PWA, Look A/B
  theme colors; service worker **v2** caches `workdata-shell-v2` /
  `workdata-api-v2` and serves navigations, shell/static assets and cacheable
  API GETs **network-first** when online (responses cached; offline falls back
  to cache, or 503 with no saved data); mutations/auth/export/attachments never
  cached; offline reloads use the cached app shell.
- Offline banner "Offline — showing last saved data"; offline 401 keeps the
  cached read-only view; offline action queue (step tick, start/block/resume/
  complete with proof text; optionally create) in IndexedDB/localStorage,
  "Queued (N)" + **Retry**, ordered flush with `client_event_id` idempotency
  and inline per-action 409/422 errors. Offline photos (built): while offline
  the Photo form saves image + optional caption/step in IndexedDB on the
  device, shows queued tiles with remove, counts them in **Queued (N)**, and
  uploads in order on reconnect; permanent errors stay inline for retry/remove.
  JPEG/PNG/WebP photos whose longest side exceeds 1920px or size exceeds 10 MB
  are downscaled/re-encoded client-side (quality 0.85, PNG/WebP fall back to
  JPEG when over limit) before upload or offline queueing; GIF and undecodable
  images are unchanged (server validation stays authoritative).

### Tags, saved views, bulk edits and archive (built, `0019`/`0020`)

- Tags: `work_items` carry up to 10 tags (trimmed lowercased names 1–24 chars);
  item `PATCH {tags: [...]}` replaces the list, creates tag rows on demand and
  logs `updated` with tag changes. `GET /api/items` accepts `tag=<name>`
  (repeated/comma) and `archived=true|false` or `view=archived`. Item cards
  show tag chips linking to All work filtered by tag; Item detail has a Tags
  card with add input + suggestions from `GET /api/tags`.
- Saved views: per-user (`GET/POST/DELETE /api/saved-views`), max 20, names
  1–60 chars unique per user, `query_params` limited to list filter keys
  (view, state, type_id, owner_id, team_id, queue, priority, order, q, tag,
  archived). All work shows a Saved views bar (select, Save view with name,
  Delete).
- Bulk edits: `POST /api/items/bulk` for member/manager/admin (max 100 ids);
  `changes` only `owner_id`, `team_id`, `due_on`, `add_tags`, `remove_tags`;
  each item applied in its own transaction through `update_item` (team rules,
  closed-item 409s reported per item in `results`); response `{results:
  [{id, ok, error?}], updated}`. All work has Select mode with checkbox
  selection and a Bulk actions bar (owner, team, due/clear due, add/remove
  tags, Apply to selected, per-item errors).
- Archive: only `done`/`cancelled` items can be archived (`POST
  /api/items/{id}/archive|unarchive`, member team rules/manager/admin); sets/
  clears `archived_at`, logs `archived`/`unarchived`. Archived items are
  excluded from default lists/overview counts/query unless `archived=true`/
  `view=archived`. UI: **Archive**/**Unarchive** in State actions and an
  **Archived** badge on card/detail.

### Parts and AI split suggestions (built, `0015`)

- Parent/child parts: `POST /api/items/{id}/parts` creates a child item
  (`parent_id`; optional owner/team/due/type/checklist) and logs `part_added`;
  `{parts: [{...}]}` (1–20) creates several in one transaction and returns
  `{item, parts}`; parent Complete stays gated until every part is `done`.
  Parts are reassigned via `PATCH /api/items/{id}` (same team rules). Item JSON
  adds `parts_overdue` (non-closed parts with `due_on < today`) and
  `rollup_overdue` (open parent overdue itself or via a non-closed part);
  overdue list/overview include such parents (no own due date needed).
- AI split suggestion: `POST /api/items/{id}/parts/propose` (read-only, 2–6
  suggestions; see API) asks the configured local model using the parent
  title/subject/details/type/checklist and team members. Item detail Parts
  card shows **Suggest parts with AI** (local AI on, item editable): editable
  suggested rows (title, owner, note, remove) and **Create these parts**,
  which creates each via `POST .../parts` and marks created badges; nothing is
  written before confirm.

### Config export/import (built)

- Admin `#/admin/config` page: export (`GET /api/admin/config-export`,
  `work-data.config` v1: schema, version, company name/slug, work_types,
  recurrence_rules, checksum; no secrets/ids) and JSON file import with
  **Preview import** (`dry_run: true`) then **Apply import**. Preview shows
  counts and conflicts; apply creates missing types/rules, skips identical
  entries and never overwrites differing ones. Admin only.

### Notifications, digests and escalations (built, `0014`)

- In-app inbox `#/notifications` (unread badge in sidebar/phone account sheet,
  Mark read / Mark all read, loading/empty/error). API: `GET
  /api/notifications` (own newest first + unread count), `POST
  /api/notifications/{id}/read`, `POST /api/notifications/read-all`, `POST
  /api/notifications/run-digest` (admin; optional `{today}`), `GET/PATCH
  /api/admin/notifications/config` (admin).
- Digests/escalations: `scripts/send_digest.py` / `make digest` builds
  idempotent daily items (`due_soon`/`overdue`/`blocked`/`assigned`) and
  escalates overdue items (`overdue_after_days`, `repeat_every_days`,
  `stop_on_done`, team lead with admin fallback); `notify_completed` fires on
  completion. Optional outbound: SMTP via `WD_SMTP_*` env (disabled default)
  and `webhook_url` config; best-effort with logged failures. Admin Settings →
  Notifications UI (`#/settings/notifications`) configures digest/escalation/
  webhook settings and **Run digest now**; quiet hours/retention are not built.

### Item comments (built, `0013`)

- Text-only comments on Item detail (**Comments** card: oldest first, compose
  **Post comment**, inline errors, delete confirm; viewers read-only); kept
  out of `item_events`/history/export. `GET/POST /api/items/{id}/comments`
  (all signed-in read; member/admin/manager post), `DELETE
  /api/items/{id}/comments/{cid}` or `/api/comments/{cid}` (author or
  admin/manager). No edit/photos in v1.

## API

All routes return JSON. Domain errors use `{"detail": "..."}` with 400
(validation), 403 (team action not allowed), 404 (missing), 409
(invalid transition / incomplete checklist / duplicate / guardrail), 413
(over-limit upload), 405 (method not allowed on existing resource). Every route below except `GET /api/health`,
`POST /api/auth/login` and `POST /api/auth/logout` requires a signed-in
session (401 otherwise) and checks the role shown.

| Method & path | Role | Purpose |
|---|---|---|
| `GET /api/health` | public | DB ping, version, company name, config version; 503 `{status: "error"}` when DB unreachable |
| `POST /api/auth/login` | public | `{email, password}` → 200 `{user}`, sets `wd_session` cookie; 401 generic, 403 `account disabled` |
| `POST /api/auth/logout` | public | Deletes current session if any, clears cookie → `{ok: true}` |
| `GET /api/auth/me` | signed in | Effective user `{id, email, name, role, person_id, active}` + `is_tester` + `impersonating` |
| `PATCH /api/auth/me` | signed in | `{name}` (1–100 chars) updates own name; audited; returns `/api/auth/me` shape; 400 invalid |
| `GET /api/tags` | signed in | `{tags: [{id, name, count}]}` sorted by name |
| `GET /api/saved-views` | signed in | Own views `{views: [{id, user_id, name, query_params, created_at}]}` oldest first |
| `POST /api/saved-views` | signed in | `{name, query_params?}` → 201 view; name 1–60 chars, max 20 per user (409), duplicate name 409; `query_params` only list filter keys (view, state, type_id, owner_id, team_id, queue, priority, order, q, tag, archived) |
| `DELETE /api/saved-views/{id}` | signed in | 204; only own views (else 404) |
| `POST /api/auth/change-password` | signed in | `{current_password, new_password}` → 200; wrong current 400; weak new 400; revokes all sessions |
| `GET /api/admin/users` | admin | All users (safe shape, no password hash), ordered by created time/email |
| `POST /api/admin/users` | admin | `{email, name, role?, person_id?}` → 201 `{user, generated_password}` |
| `PATCH /api/admin/users/{id}` | admin | `{name?, role?, active?, person_id?}` → 200 `{user}`; 409 on self-role/self-deactivate or last-active-admin guard |
| `POST /api/admin/users/{id}/reset-password` | admin | Generates password once, revokes user's sessions → 200 `{generated_password}` |
| `GET /api/config` | any role | Company name/slug, `config_version`, states, open states, priorities, attachment limits (max bytes, max per item), `test_mode`, `ask_enabled`, `stt_enabled`, `workers_see_all` |
| `GET /api/test/users` | tester + test mode | Active users `{id, name, email, role}`; 404 off/non-tester |
| `POST /api/test/switch` | tester + test mode | `{user_id}` sets session impersonation target → effective `/api/auth/me`; 404 off/non-tester |
| `POST /api/test/return` | tester + test mode | Clears impersonation → effective `/api/auth/me`; 404 off/non-tester |
| `GET /api/people` | any role | Active people `{id, name, title, email, team_id, team_name}` |
| `GET /api/admin/people` | any role | All people (active and inactive), by name: `{id, name, title, email, active, team_id, team_name, linked_user_id, open_count, overdue_count}`; scoped `member` gets only own team/teammates (or self when teamless) with scoped counts |
| `POST /api/admin/people` | admin, manager | `{name, title?, email?, team_id?}` → 201 `{person}`; duplicate email 409 |
| `PATCH /api/admin/people/{id}` | admin, manager | `{name?, title?, email?, active?, team_id?}` → 200 `{person}`; `team_id:null` clears team; no delete |
| `GET /api/admin/teams` | any role | Teams by name with `lead_id`, `lead_name`, `active`, `created_at`, `member_count`, `open_count`, `overdue_count`; scoped `member` gets own team only (empty when teamless) with scoped counts |
| `POST /api/admin/teams` | admin, manager | `{name, lead_id?, active?, member_ids?}` → 201 `{team}`; duplicate name 409 |
| `PATCH /api/admin/teams/{id}` | admin, manager | `{name?, lead_id?, active?, member_ids?}` → 200 `{team}`; `lead_id:null` clears lead; `member_ids` replaces roster; duplicate 409 |
| `POST /api/items/bulk` | member (team rules), admin, manager | `{ids, changes}` max 100 ids; `changes` keys `owner_id`, `team_id`, `due_on`, `add_tags`, `remove_tags` (at least one); per-item transaction + `updated` event; returns `{results: [{id, ok, error?}], updated}` |
| `POST /api/items/{id}/archive` · `/unarchive` | member (team rules), admin, manager | Archive only `done`/`cancelled` → sets `archived_at` + `archived` event (409 otherwise/already archived); unarchive clears + `unarchived` event; returns item |
| `POST /api/items/{id}/parts` | member (team rules), admin, manager | `{title, owner_id?, team_id?, due_on?, type_id?, checklist?, subject?, details?}` → 201 `{item}` child part, or `{parts: [{...}]}` (1–20) → 201 `{item, parts}` all-in-one-transaction; sets parent gate |
| `POST /api/items/{id}/parts/propose` | member (team rules), admin, manager | Read-only AI split suggestion (local `ai` configured, parent must have a team, rate-limited): `{item_id, parts: [{title, owner_id?, note?}], model}` with 2–6 suggestions; owners limited to team members; writes nothing |
| `GET /api/overview?today=&owner_id=&team_id=&asset_id=&priority=&order=` | any role | Counts + overdue / due today / next 7 days / unscheduled buckets; `priority` filter; `order` `due`\|`priority`; scoped `member` counts/buckets intersect the visible set |
| `GET /api/items?view=&state=&type_id=&owner_id=&team_id=&asset_id=&queue=&priority=&order=&q=&tag=&archived=&today=&limit=&offset=` | any role | Filtered, paginated list. `view`: `open` (default), `overdue`, `today`, `week`, `unscheduled`, `done`, `cancelled`, `closed`, `archived`, `all`; `queue=team` = `team_id` set and `owner_id` null; `tag` = one or more names; `archived=true\|false`; `asset_id` = asset subtree; `order` `due`\|`priority`; archived items excluded unless `view=archived` or `archived=true`; scoped `member` list/counts intersect the visible set (`owner_id`/`team_id` only narrow) |
| `POST /api/items` | member, manager, admin | Create item (`type_id`, `title`; optional `subject/details/owner_id/team_id/due_on/priority/checklist/field_values/handoff`) → 201 full item; duplicate handoff source 409 |
| `GET /api/items/{id}` | any role | Full item with `steps`, `events`, `attachments` metadata (no paths/stored names); out-of-scope `member` → 404 |
| `PATCH /api/items/{id}` | member (team rules), admin, manager | Edit fields incl. `field_values` (merge semantics) and `team_id`; actor from session; 403 when a member fails the item team's lead/member rule |
| `POST /api/items/{id}/transition` | member (team rules), admin, manager | `{action, proof_note?, reason?}` → updated item; same team rule (403) |
| `POST /api/items/{id}/steps/{step_id}` | member (team rules), admin, manager | `{done}` → updated item; same team rule (403) |
| `POST /api/items/{id}/attachments` | member, manager, admin | `multipart/form-data`: `file` required image, optional `step_id`, `caption` (≤200) → 201 metadata; 400/413/409 rules |
| `GET /api/attachments/{id}/file` | any role | Image bytes with stored `Content-Type` and `X-Content-Type-Options: nosniff`; 404 unknown/missing or out-of-scope `member` |
| `DELETE /api/attachments/{id}` | member, manager, admin | Removes row and stored file → `{ok: true}`; 409 item closed |
| `GET /api/types` | any role | Types with `item_count`, `open_count`, `require_photo`, `fields` |
| `POST /api/types` | admin, manager | Create type (`name`, `description`, `default_checklist`, `default_recurrence_days`, `require_photo?`, `fields?`) → 201; 400 invalid definitions (`PATCH /api/types/{id}` admin/manager) |
| `GET /api/recurrences` | any role | Rules with type/owner names and `spawned_count` |
| `POST /api/recurrences` | admin, manager | Create rule (`type_id`, `title`, `subject`, `details`, `owner_id`, `interval_days`, `next_due_on`, `checklist?`) → 201 |
| `POST /api/recurrences/run?today=` | member, manager, admin | Spawn due items → `{today, created: [{id, title, due_on, recurrence_id}]}`; history actor `System`/`Schedule` |
| `PATCH /api/recurrences/{id}` | admin, manager | `{active}` pause/activate rule |
| `GET /api/export/events?since_seq=0&limit=500` | admin or service token | Read-only `work-data.events` v1 export; `seq` ascending, limit max 1000; 403 member/viewer |
| `GET /api/query/items?state=&type=&owner=&team=&due_before=&due_after=&completed_before=&completed_after=&overdue=&blocked=&handoff_source_id=&q=&limit=&offset=` | any signed-in session or service token | Deterministic AND-filtered list `{items,total,limit,offset}`; inclusive date bounds; order `due_on` asc nulls last, `created_at` desc, `id` asc; limit default 50 max 200; invalid params 400; `member` browser sessions scoped to the visible set |
| `GET /api/query/items/{id}` | any signed-in session or service token | Full item detail (steps, fields, attachment metadata, export-shaped events, handoff fields); 404 unknown/out-of-scope `member` |
| `GET /api/query/events?since_seq=&limit=` | any signed-in session or service token | Same `work-data.events` v1 document as `/api/export/events`; limit max 1000; invalid params 400; `member` browser sessions scoped, service token unchanged |
| `POST /api/query/ask` | any signed-in session or service token | AI query planner: `{question}` → planned deterministic queries over items/events + answer, `queries`, `citations`; member-scoped; 503 when local `ai` not configured; rate-limited; read-only |
| `GET /api/context?q=&limit=&offset=` · `GET /api/context/{id}` | any role | Imported context list (newest synced first, `{items,total,limit,offset}`) and read-only detail; 404 unknown |
| `DELETE /api/admin/context/{id}` | admin | Deletes one imported context row → `{ok: true}`; 404 unknown |
| `GET /api/admin/config-export` | admin | Download `work-data.config` v1 JSON (work types + recurrence rules, no secrets/ids) with `Content-Disposition` attachment |
| `POST /api/admin/config-import` | admin | `{config, dry_run?}` → preview (`dry_run: true`) or apply; `work-data.config` v1 validated (schema/version/checksum); creates missing work types/rules, skips identical, reports conflicts; never overwrites differing entries; returns `{ok, dry_run, counts, conflicts}`; invalid config 400 |
| `GET /api/items/{id}/comments` | any role | `{comments}` oldest first (`id, item_id, author_id, author_label, body, created_at`) |
| `POST /api/items/{id}/comments` | member, admin, manager | `{body}` 1–2000 → 201 `{comment}`; viewer 403; 400 empty/too long/404 |
| `DELETE /api/items/{id}/comments/{cid}` · `/api/comments/{cid}` | author, admin, manager | 204; others 403 |
| `POST /api/items/{id}/verify` | admin, manager, team lead | `{note?}` signs off a done item needing `require_signoff`; sets verified fields + `verified` event; 409 otherwise |
| `GET /api/assets` · `GET /api/assets/{id}` | any role | Asset tree/list and detail with counts |
| `POST /api/assets` · `PATCH /api/assets/{id}` | admin, manager | Create/edit asset (`name`, `kind`, `parent_id`, `active`); no delete |
| `GET /api/admin/audit` | admin | Append-only audit log with kind/actor filters + pagination |
| `GET /api/notifications?limit=&offset=` | signed in | Own notifications newest first + unread count |
| `POST /api/notifications/{id}/read` · `/api/notifications/read-all` | signed in | Mark one own / all own read; other users' ids 404 |
| `POST /api/notifications/run-digest` | admin | Run digest for today or `{today}` |
| `GET /api/admin/notifications/config` · `PATCH` | admin | `overdue_after_days`, `repeat_every_days`, `stop_on_done`, `webhook_url` |

Item JSON: all `work_items` columns plus `type_name`, `owner_name`,
`completed_by_name`, `team_name`, `asset_name`, `tags` (names),
`archived_at`, `verified_at`/`verified_by_name`/`verify_note`, `unverified`,
`parent_id`, `steps_total`, `steps_done`, `fields`
(ordered snapshot definitions with current `value`, `null` when unset);
`GET item` adds `steps`, `events` (newest first) and `attachments` metadata
plus `require_photo` from the type. Dates/timestamps are ISO strings. Handoff
columns are null when not handed off.

## State machine

| Action | Allowed from → to | Notes |
|---|---|---|
| `start` | `open` → `in_progress` | sets `started_at` |
| `complete` | `open`, `in_progress` → `done` | sets `completed_at`, `completed_by`, `proof_note`; gates below |
| `block` | `in_progress` → `blocked` | stores trimmed `reason` in `blocked_reason` |
| `resume` | `blocked` → `in_progress` | |
| `reopen` | `done`, `cancelled` → `open` | keeps checklist state and field values |
| `cancel` | `open`, `in_progress`, `blocked` → `cancelled` | stores `reason` |

Invalid transitions return 409 and write no event. Unknown actions are 400.
Closed items (`done`, `cancelled`) reject checklist toggles, item edits,
attachment upload/delete, and transitions other than `reopen` (409). Item
`PATCH` merges incoming `field_values` into the stored object (setting a key
to `null` clears it); it never rewrites `field_defs`.

**Completion gates** (checked in this order on `complete`): every checklist
step must be `done` → 409 `checklist is not complete: <labels>`; if the
item's type snapshot has `require_photo: true`, at least one attachment must
exist on the item → 409 `A photo is required to complete this work`; every
`required` field in `field_defs` must have a non-empty value → 409 `Required
fields are missing: <labels>`. Photo and fields are item-level (any step's
photo counts).

## Custom fields (built)

Work types carry `fields` (admin sets via `POST /api/types`; UI admin Types
builder). Limits: max 20 fields per type; kind is `text`, `textarea`,
`number`, or `select`; key matches `[a-z][a-z0-9_]*`, ≤40 chars, unique per
type; `label` 1–80 chars from `text` (text value ≤200 chars, textarea ≤2000,
number numeric, select value one of 1–20 distinct options each ≤40 chars);
optional `unit` ≤20 chars and `min`/`max` numbers with `min <= max` only for
`number`. Unknown kind, duplicate key, invalid options or extra attributes
are 400.

New items snapshot the type's definitions into `work_items.field_defs`;
later type edits do not change existing items. `field_values` is validated
against that snapshot; numbers outside min/max are saved but flagged. `GET`
item/type responses expose ordered definitions with current values. Required
fields additionally gate `complete` (above). Deleting types/fields is not
built.

## Attachments (built)

Images only, max 10 MB per file (413 over limit), max 10 per item (409),
optional `caption` ≤200 chars and optional `step_id` belonging to the item.
Accepted MIME types `image/jpeg`, `image/png`, `image/webp`, `image/gif`,
validated by content type and magic bytes. Files are stored on local disk in
`ATTACHMENTS_DIR` (default `./data/attachments`) under random stored names;
only metadata (`id`, `filename`, `mime`, `size_bytes`, `caption`, `step_id`,
`created_at`) is returned, never the stored path/name. Image bytes come from
`GET /api/attachments/{id}/file` with stored `Content-Type` and
`X-Content-Type-Options: nosniff`. Upload/delete on closed items is 409.
Deleting removes the row and file. History logs `attachment_added` /
`attachment_removed`.

## History events

`item_events` is append-only (sequence `seq`):

| Action | When / detail |
|---|---|
| `created` | item created (may include `due_on`, `origin`) |
| `started`, `completed`, `blocked`, `resumed`, `reopened`, `cancelled` | state change (`from`, `to`; `proof_note` or `reason`) |
| `step_checked`, `step_unchecked` | checklist step toggled (detail includes `step`) |
| `updated`, `assigned` | field edits (`changes` map `from`/`to`; `field_values` entries keyed by field key) |
| `attachment_added`, `attachment_removed` | file attached to item/step or removed (`attachment_id`, `filename`, `mime`, `size_bytes`, `step_id`, `caption`) |

Detail page reads events newest first. Human actions record the session
user's `person_id` and name in `actor_label`; automatic actions use
`actor_id = null` with `actor_label` `"System"` or `"Schedule"`.

## Overview and recurrence

`overview(today, owner_id, team_id, priority)` considers non-closed items
(`open`, `in_progress`, `blocked`) and returns `counts` (`overdue`,
`due_today`, `next_7_days`, `unscheduled`, `open_total`, `in_progress`,
`blocked`, `done_this_week`) plus ordered item lists in `buckets`
(`overdue` due before today, `due_today`, `next_7_days` through today+7,
`unscheduled` with null due date). `done_this_week` counts `done` items
completed from today−6 days onward. Optional `owner_id`, `team_id`
(validated, may be inactive) and `priority` filters apply to counts and
buckets. All roles may read.

Recurrence rules are admin-created/paused; `POST /api/recurrences/run`
(member/admin, optional `today`) locks active rules with
`next_due_on <= today`, spawns one item per due occurrence (`origin:
"recurring rule: <title>"`, actor `Schedule`, checklist copied from the
rule), and advances `next_due_on` by `interval_days` until it is after today;
`last_spawned_on` is updated. Rules list includes `type_name`, `owner_name`,
`spawned_count`. No background scheduler is built — spawning is an explicit
call (UI button or `make`/script trigger).

## Event export contract (built)

`GET /api/export/events?since_seq=<int>&limit=<1..1000>` (defaults 0, 500)
returns the read-only v1 stream:

- Document: `format: "work-data.events"`, `version: 1`, `company: {name,
  slug}`, `exported_at` (UTC `Z`), `since_seq`, `last_seq`, `has_more`,
  `events` ascending by `seq`. `last_seq` is the last returned `seq` (or
  `since_seq` when empty).
- Event: `id`, `seq`, `type: "work.item.<action>"`, `source: "work_data"`,
  `occurred_at` (UTC `Z`), `dedupe_key: "work_data:<event id>"`, and `payload`
  with `item_id`, `action`, `title`, `type_id`, `type_name`, `state`,
  `from`, `to`, `due_on`, `actor: {user_id, name, person_id}`, `actor_label`,
  `detail`, `provenance` (handoff fields or null).
- Auth: admin session or bearer and read-only service token
  (`WD_EXPORT_TOKEN` env wins over `export.service_token` in company config;
  never defaulted). The token grants no other route; non-admin sessions 403.
  `make export-events` wraps the route. Export is pull-only.

## Deterministic demo

`backend/app/demo.py` seeds generated data with `random.Random(20261223)`:
8 people, 3 teams (Maintenance lead Worker 2, Compliance lead Worker 5,
Warehouse lead Worker 6; members 3/3/2), 4 work types (Inspection,
Maintenance, Task, Permit check), 50 items across states/dates (44 team-owned,
7 of them team-queue with no owner) and 3 recurrence rules.
Seeding skips when data already exists and uses stable ids; `reset` clears
and re-seeds. `make seed` invokes it.

Demo names are **Worker 1 … Worker 8** (`worker1@example.com`…
`worker8@example.com`) with member logins (dev-only default password
`worker1234`); next continues `worker9`.

## Environment variables

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL DSN used by the app and scripts |
| `TEST_DATABASE_URL` | Test database DSN (`make test` uses `work_data_test`) |
| `ATTACHMENTS_DIR` | Attachment storage directory (default `./data/attachments`, compose `/app/data/attachments`) |
| `WD_EXPORT_TOKEN` | Read-only event-export bearer token; overrides config |
| `WD_TEST_MODE` | Enables `/api/test/*` testing-account routes (`true/false`; env overrides config, default `false`) |
| `COMPANY_CONFIG` | Optional path to company config (default `config/company.json` if present) |
| `SESSION_TTL_HOURS` | Session lifetime in hours (default `168` = 7 days) |
| `WD_COOKIE_SECURE` | Forces the `Secure` cookie flag when set true |
| `WD_LOGIN_MAX_FAILS` | Failed logins per normalized email + client IP before 429 (default `5`) |
| `WD_LOGIN_WINDOW_S` | Login failure window/retry window in seconds (default `900`) |
| `WD_WORKERS_SEE_ALL` / `WD_VISIBILITY_WORKERS_SEE_ALL` | Overrides `visibility.workers_see_all` for member read scoping (`true/false`; env wins) |
| `WD_AI_PROVIDER` · `WD_AI_MODEL` · `WD_AI_BASE_URL` · `WD_AI_API_KEY` | Optional local AI block override (loopback/private-LAN only; key env-only) |
| `WD_STT_PROVIDER` · `WD_STT_MODEL` · `WD_STT_BASE_URL` · `WD_STT_API_KEY` | Optional speech-to-text block override (same rules) |

Headless UI checks read `WD_PASSWORD`, `WD_EMAIL`, `WD_BASE`, `WD_ROUTE`,
`WD_OUT`, `WD_EXPECT`, `WD_ABSENT`, `WD_ABSENT_SELECTOR`, `WD_DARK`,
`WD_PHONE`, `WD_NO_LOGIN`, `WD_CHECK_EMAIL`.

## Tests and checks

- `make test` runs `scripts/run_tests.py` against `work_data_test`. The suite
  contains **236** `def test_` cases (auth/roles, visibility scoping,
  impersonation, teams, fields, attachments, export, handoff, tags/views/
  archive, checklist, recurrence, ask/context, config export/import, API and
  UI contract tests).
- `.opencode/checks.json` defines **9** headless Chromium screenshot checks:
  `now`, `all-work`, `new-work`, `item-detail`, `schedule`, `types`, `login`,
  `dark`, `phone`. No dedicated check for tags/views/bulk/archive, parts
  propose or config export/import yet.
- `harness_check` validates the OpenCode harness configuration; this docs
  rewrite did not modify `.opencode` or any code.

## Built status summary

Built: local accounts/sessions/role guards, admin user management and own
name edit (`PATCH /api/auth/me`); testing account impersonation (`WD_TEST_MODE`,
`is_tester`); people/teams (3 demo teams: Maintenance, Compliance, Warehouse)
with full `manager` work/people/teams/types/recurrences permissions; worker
visibility scoping (`visibility.workers_see_all`, default false; member sees
own/team/created work, API scoping incl. query/people/teams/attachments); work
items with checklist, priority/due, state machine, assignment, provenance
handoff; deterministic demo seeding (8 people, 3 teams, 4 types, 50 items, 44
team-owned, 7 team-queue); Now/All work/overview filters; custom fields; image
attachments; recurrence rules and manual run; read-only event export and
deterministic `/api/query/*` (browser sessions + service token) plus AI query
planner `/api/query/ask`; Ask AI/STT/context (`0011`) with preview mode,
query-planner wiring, admin Context page/delete, `import-context --prune` and
weighted keyword retrieval; PWA/offline v2 (network-first SW, action queue,
offline photo queue, client-side image resize); notifications/digests/
escalations (`0014`) with admin Settings → Notifications; item comments
(`0013`); tags, per-user saved views, bulk owner/team/due/tag edits and
archive/unarchive (`0019`/`0020`); child parts with AI split suggestion
endpoint + review/create UI (`0015`); sign-off/verify (`0017`); assets,
locations and QR labels (`0018`); append-only audit log and admin page
(`0016`); admin config export/import (`#/admin/config`); login rate limiting;
Worker 1…8 demo logins (`0012`); Settings shell (Profile/Password, Appearance,
Notifications, AI, Testing, About; default Look B dark, no header theme
toggle); grouped desktop sidebar (AI/WORK/PEOPLE/OPERATIONS/ADMIN) + phone
shell; backup/restore scripts and Docker Compose stack. **Not built / partial**
leftovers — shared views, tag admin, per-step proof, wider audit scope, testing
admin controls, quiet hours and other gaps — are in
[`PLANNED.md`](PLANNED.md).

## Open risks

- Attachments are local-disk files: no orphan sweeper, no thumbnails, and the
  `require_photo` gate is item-level rather than step-level.
- Event export is pull-only; the bearer token is read-only and intended only
  for the export route. No push/webhook delivery or external connector to
  `Company_Integration` / `Data_Website` is built.
- Editing a type's field definitions does not migrate existing items
  (snapshotted by design); no field/type deletion or migration tooling.
- Login rate limiting is in-memory per normalized email + client IP per
  process (resets on restart; reverse proxy adds durable protection); audit
  log exists (`0016`) but login/failed-login events, config/notification
  changes and retention/export are not covered; no automatic user↔person
  linking (`person_id` is set explicitly by an admin).
- The `manager` role grants work actions (create items, attachments, schedule
  run), people/teams/types/recurrences/assets management, comments, sign-off
  and archive/bulk edits, but not users, config export/import, context delete
  or audit read (admin-only). Shared views, tag admin and other gaps remain in
  `PLANNED.md`.
