# CONCEPT.md

The product idea in plain language and the source of truth for what Work Data
is and why. Built contracts live in [`Information.md`](Information.md) and
[`UI.md`](UI.md); planned/not-built detail lives in [`PLANNED.md`](PLANNED.md).

## Problem and boundary

Work Data is a small self-hosted system a company installs to track **what
needs doing now**: every job is a work item with a type, owner, due date,
state, checklist and history. The Now view shows overdue, due today, next 7
days and undated work. Types, checklists, fields and recurrence are
per-install configuration, not code — **never per-company forks**.

| Question | Owner |
|---|---|
| What did we say, promise, decide — and why? | `Company_Integration` (communication memory) |
| What does the data say — charts, figures, forecasts? | `Data_Website` (reporting) |
| **What needs doing now, in what state, with what proof?** | **`Work_Data`** |

- A decision belongs to communication; the work it creates can be handed to
  Work Data as an ordinary item. Work can also exist with no decision or
  communication (routine recurring checks), so Work Data is standalone.
- Phase 1 is standalone with **no connectors** and generated demo data only;
  a work item starts where a decision ends and shares no record with siblings.
- Identity is **local accounts only** (users, passwords, roles, sessions in
  Work Data); no SSO or shared login. Company-specific examples use the suite
  convention `Company` / `company`, `Company 1` / `company1`, ….
- **Proof includes photos (`img`, built):** images attach to items or steps,
  are served only to signed-in users, and a type can require a photo to
  complete.
- **Typed readings stay on the item (custom fields, built):** text, number
  (unit, optional min/max flag), select or textarea, snapshotted per item;
  required fields gate completion. No formulas or charts here.

## Core object: the work item

A work item is anything a company needs to get done. It carries:

- **Type** — configured per company; default checklist, optional default
  recurrence and optional custom fields / photo requirement.
- **Identity** — title, subject/location/asset (free text), details.
- **Ownership** — optional person owner and optional team owner (team queue).
- **Time** — optional due date and creation timestamp.
- **Priority** — low / normal / high.
- **State** — `open`, `in_progress`, `blocked`, `done`, `cancelled`.
- **Checklist** — ordered steps ticked off with actor and time.
- **Proof** — completion note at finish plus (built) images on item or steps.
- **History** — immutable events for creation, changes, steps, state,
  assignment, proof, handoff and attachments; actor comes from the session.
- **Recurrence link** — set when spawned by a recurring rule.

## State machine

- `start`: `open` → `in_progress`; `block`: `in_progress` → `blocked` with a
  reason; `resume`: `blocked` → `in_progress`.
- `complete`: `open` or `in_progress` → `done`, only when every checklist
  step is done, required fields are filled and (if required) a photo exists;
  records optional proof note and actor.
- `cancel`: any open state → `cancelled`; `reopen` applies to `done` and
  `cancelled` → `open` (keeps checklist ticks and field values, clears
  completion fields). Closed items reject other changes; invalid transitions
  return 409 and write no event.

## Recurrence

A rule says work with this title/type/owner/checklist is due every N days
starting at `next_due_on`. Running the schedule creates an item for each
occurrence due on or before today, then advances `next_due_on`; re-running is
idempotent. Recurrence exists whether anyone talked about it; the Schedule
page and manual run are built.

## People, teams and workers

- `people` is the work roster (name, title, email, active, optional team);
  local users optionally link to one person. Demo people use `user1@`…`user8@`
  as `User 1`…`User 8`; new people continue the numbering.
- `teams` (one level, unique name, optional lead, active) group people; a
  person belongs to one team, and work may be owned by a team (team queue)
  with an optional person owner. Teamless workers still own and receive
  personal work; team filters are optional.
- **Workers and Teams are built:** `#/workers` lists people (admin edits);
  `#/teams` lists teams and counts (admin/manager edits). Team-lead assignment
  rights and wider follow-ups are in [`PLANNED.md`](PLANNED.md).
- **Phone-first, desktop first-class:** Work Data is the suite's phone-first
  product (field work, camera photo capture); desktop is a full supported
  target too, with an adaptive shell (sidebar on desktop, header + bottom
  tabs on phone). Every surface works on both; see [`UI.md`](UI.md).

## Roles

Built roles are `viewer`, `member`, `manager`, `admin` (default `member`);
role changes apply immediately and the API is the security boundary.

- **viewer** — read-only across built views, no create/edit/transition/run.
- **member** — all work-item actions, checklist steps, attachments, field
  values, assignment and manual schedule run.
- **manager** — currently manages Teams (create/edit via admin teams API);
  wider manager work permissions are planned in [`PLANNED.md`](PLANNED.md).
- **admin** — everything, plus Users, people management, work types,
  recurrence rules and event export; guards prevent removing the last active
  admin.

## Handoff, testing and Ask AI

- **Decision → work handoff (built):** explicit API-only `POST /api/items`
  with a `handoff` object from Company Integration decisions/commitments
  (`member`/`admin`); provenance snapshot appears in the “Why this work”
  card. Event export (`GET /api/export/events`) is built. Product rule:
  automated/AI intake is the intended primary source, recurrence next, and
  manual New work the fallback; automatic intake and the deterministic
  query/AI planner are planned ([`PLANNED.md`](PLANNED.md)).
- **Testing account / impersonation (built):** behind `WD_TEST_MODE`, a user
  flagged `is_tester` (set via CLI) can switch among active users and return;
  a persistent “Testing as …” banner shows; the admin UI for the flag is not
  built, and nested impersonation is not allowed.
- **Ask AI, voice/STT, task splitting, PWA/offline and other backlog** are
  **not built**; Ask is planned read-only Q&A with confirmed creation only.
  Full contracts and status live in [`PLANNED.md`](PLANNED.md).

## What Work Data is not

- Not a communication tool: no chat, mail, threads, decisions, commitments
  or inbox; Ask AI is not a channel.
- Not a reporting suite: no dashboards, charts, forecasts or reporting
  exports; only plain current-state counts. Event export is an integration
  feed. Trends belong to Data Website.
- Not money/transactions (invoicing, payments, reconciliation).
- Not an external-facing portal yet (outsider forms/uploads; later intake
  likely). Explicitly out of identity scope: SSO/OIDC, email verification,
  email password reset, external portal sign-in, self-registration and MFA.
  Admin audit log and login rate limiting are not built (see
  [`PLANNED.md`](PLANNED.md)).

Planned or not-built slices — automatic AI intake, Ask AI/STT, query layer,
task splitting, wider manager/Teams follow-ups, PWA/offline, etc. — are
tracked in [`PLANNED.md`](PLANNED.md).
