# PLANNED.md

Single home for Work Data's **queued or unbuilt** work: remaining gaps on
partial slices, not-built features and open decisions. Built contracts live in
`docs/Information.md`, `docs/UI.md`, `docs/CONCEPT.md`, `docs/INSTALL.md`,
`docs/AGENT.md`, `docs/OVERVIEW.md` and `README.md`; fully built slices are listed once under
Built (reference) at the end.

Status: **NOT BUILT** = contract accepted, no verified code; **PARTIAL** = core
shipped, listed gaps remain. When a gap ships, update the owning doc and trim
the entry; when a slice has no queued gaps left, move it to Built (reference).

## Migration numbering

- Existing on disk: `0001_init`, `0002_identity`, `0003_attachments`,
  `0005_fields`, `0006_handoff`, `0007_impersonation`, `0008_teams`,
  `0009_people_title_null`, `0010_manager_role`, `0011_context`,
  `0012_multi_user_person`, `0013_comments`, `0014_notifications`,
  `0015_split`, `0016_audit`, `0017_signoff`, `0018_assets`,
  `0019_tags_views`, `0020_archive` (`.sql`); no `0004`.
- Numbers stay fixed and are never reused; the next migration number is `0021`.

## 1. Task splitting — leftovers (PARTIAL)

- Built: child parts (`POST /api/items/{id}/parts`), Parts card, parent Complete
  gate, `part_added` events; backend AI suggestion endpoint `POST
  /api/items/{id}/parts/propose` (read-only, 2–6 parts, no writes) and the
  frontend AI split review/confirm flow (**Suggest parts with AI** → edit
  suggested title/owner/note → **Create these parts**).
- Queued: bulk split, reassign parts, parent rollups in counts/overdue.

## 2. PWA / offline — leftovers (PARTIAL)

- Built: PWA v2 shell (`workdata-shell-v2` / `workdata-api-v2`, network-first
  with offline cache fallback), offline action queue and offline photo queue
  (IndexedDB, camera capture, auto-flush on reconnect), client-side photo
  resizing (1920px max / 10 MB, JPEG/PNG/WebP, quality 0.85; GIF unchanged).
- Queued: per-step `require_photo`, thumbnails, non-image file types, offline
  login. Open: browser storage limits (iOS), capture size caps.

## 3. Notifications — leftovers (PARTIAL)

- Built: inbox, digests/escalations, SMTP/webhook, admin Settings →
  Notifications, in-app comment notification kind (unwired).
- Queued: quiet hours/timezone, comment notification wiring, retention/
  archiving.

## 4. Item comments — leftovers (PARTIAL)

- Built: text comments on Item detail + API (`0013`).
- Queued: edit, comment photos, comment notifications, export/history
  inclusion, moderation.

## 5. Proof and verifier rules — leftovers (PARTIAL)

- Built: `require_signoff`, verify endpoint/UI, history event, reopen clears
  (`0017`).
- Queued: reject/return-with-reason, per-step proof, separation of duties,
  unverified filter, multi-verifier.

## 6. Assets and locations — leftovers (PARTIAL)

- Built: assets tree, item/overview filters, QR labels (`0018`).
- Queued: team scoping, merge/rename history, quick-add from forms, in-app
  phone QR scanning/offline QR (v2).

## 7. Tags, saved views, bulk actions, archive — leftovers (PARTIAL)

- Built: tags, per-user saved views, bulk owner/team/due/tag edits, archive/
  unarchive (`0019`/`0020`).
- Queued: shared/team views, tag rename/merge/admin UI, bulk state changes and
  bulk archive, lead/owner archiving, archived export/query effects, tag colors.

## 8. Admin audit log — leftovers (PARTIAL)

- Built: append-only `audit_log` (`0016`), admin API/filters and `#/admin/audit`.
- Queued: manager read scope, login/failed-login events, logging context
  import/config/notification changes, retention/export/tamper protection.

## 9. Ask AI, context and query layer — leftovers (PARTIAL)

- Built: `#/ask` (wired to `POST /api/query/ask`, 4-prompt limit/New
  conversation, preview mode when AI is off), STT, context import with
  `--prune`/`--dry-run`, admin `#/admin/context` delete (`DELETE
  /api/admin/context/{id}`), deterministic `/api/query/*` for browser sessions
  (member-scoped) and service token, AI query planner `POST /api/query/ask`
  (local `ai` required), weighted keyword retrieval (title weight, stopwords,
  OR terms).
- Queued/open: better paraphrase/semantic retrieval (still keyword-based),
  stored history/charts/image understanding (none in v1); machine-token
  provisioning/rotation and caller ownership, team filters in query v1
  contract.

## 10. Login rate limiting — leftovers (PARTIAL)

- Built: in-memory per-process limiter with inline 429 + `Retry-After`.
- Queued: durable shared store, proxy-trust config, admin unlock.

## 11. Config export/import — open follow-ups (PARTIAL)

- Built: admin `#/admin/config`, `GET /api/admin/config-export`, `POST
  /api/admin/config-import` (dry-run preview/apply, conflicts 409, idempotent,
  work types + recurrence rules).
- Queued: update/overwrite strategy for differing existing types, company
  labels block, forward-compatible schema versions.

## 12. Testing account — admin controls (NOT BUILT)

- Granting/revoking `is_tester` is CLI-only (`make user --tester`); admin UI/API
  to toggle it and extra admin testing controls are queued.

## Built (reference)

- Item fields — admin field builder, item snapshot, completion gate (`0005_fields`).
- Teams and Workers — Workers/Teams pages, team queue, lead rules, claim task (`0008`–`0010`).
- Demo teams — 3 teams (Maintenance, Compliance, Warehouse); 8 people, 4 types, 50 items, 44 team-owned, 7 team-queue.
- Manager role — full work actions (create items, attachments, schedule run), people/teams/assets/types/recurrences management; admin-only users/config/context delete/audit.
- Worker visibility scoping — `visibility.workers_see_all` default false; member sees own/team/created work; API scoping incl. query/people/teams/attachments; member hints/not-found.
- Identity and accounts — local sessions, roles, admin users, password change, `PATCH /api/auth/me`.
- Testing account — `WD_TEST_MODE`, `is_tester`, `/api/test/*`, impersonation banner.
- Demo identities — Worker 1…8 and logins (`0012`).
- Notifications, digests, email/webhook, escalations — inbox + Settings → Notifications (`0014`).
- Item comments — Comments card + API (`0013`).
- Task splitting parts — `POST /api/items/{id}/parts`, Parts card, parent Complete gate (`0015`).
- Proof/verifier sign-off — `require_signoff`, verify endpoint/UI (`0017`).
- PWA/offline v2 + photo queue — network-first service worker, action/photo queues, image resizing.
- Assets, locations + QR labels — Assets page/detail/label (`0018`).
- Tags, saved views, bulk actions, archive — `0019_tags_views.sql`, `0020_archive.sql`.
- Deterministic query + AI planner — `/api/query/*` (browser sessions + service token), `POST /api/query/ask` (local `ai` only).
- Ask AI, context, STT — `#/ask` (preview mode, default question, fixed composer, 4-prompt limit), `#/context/:id`, `#/admin/context`, `/api/ask`, `/api/stt`, `import-context --prune` (`0011`).
- Config export/import — `#/admin/config`, `/api/admin/config-export|config-import`.
- Admin audit log — `0016_audit.sql`, `#/admin/audit`.
- Event export + Decision → work handoff — `work-data.events` v1, handoff snapshots (`0006`).
- Settings shell — Appearance, Account, Notifications (admin), AI (admin), Testing, About; default theme Look B dark.
- Shell navigation — grouped desktop sidebar (AI/WORK/PEOPLE/OPERATIONS/ADMIN); phone header + account sheet groups (AI/PEOPLE/OPERATIONS/ADMIN).
