# UI.md

The built UI contract for **Work Data**: surfaces, navigation, visual and
accessibility rules. Read before changing frontend layout, routing or styling.
Implementation status lives in [`Information.md`](Information.md); remaining
unbuilt slices (shared views, tag admin and other follow-ups) are in
[`PLANNED.md`](PLANNED.md).

## Why the UI exists

A worker opens Work Data to answer one question: **what needs doing now, and
what state is it in?** Lists stay scannable; an item's detail and history live
on their own page. Every number shown is real API data.

## Look and theme

Default is **Look B — dark warm**; theme is changed only in **Settings →
Appearance** (there is no theme toggle in the task header, desktop top bar or
phone header). Look A — clean light stays available there. Both use the same
shapes, spacing and type sizes: light/dark surfaces, 1px `--line` border,
radius ~10–14px, calm shadows, no gradients or glow. Body 15px system sans,
headings 18/28px, mono for dates/ids where useful, max content width ~1180px.

```
Look A: --bg #EDEDED  --surface #FFFFFF  --raised #F7F7F7  --line #D6D3CE
        --text #1C1A17  --muted #6E6962  --code-bg #F3F1EE  --code-text #2A2724
        --yellow #E0A800 (ok/highlight/primary, active nav)
        --orange #E8740C (warning/due today/in-progress)
        --red #D64545 (fail/overdue/destructive)
        --purple-title #7E57C2 (container/nav group titles only)
        --purple-soft #A98BD8 (inner labels only)

Look B: --bg #14110E  --surface #1F1B17  --raised #29241E  --line #3A332B
        --text #F3EEE7  --muted #A89F93  --code-bg #100D0B  --code-text #EADFCE
        --yellow #FFC233  --orange #FF8A3D  --red #EF5B5B
        --purple-title #9270D0  --purple-soft #C7A8FA
```

- No blue/cyan/green accents. Yellow = ok/highlight/primary; orange = warning /
  due today / in progress; red = fail / overdue / destructive; purple =
  separation for container/nav titles and inner labels. Orange and warm red
  are ordinary accents alongside yellow, not errors-only; actual errors and
  failures use pure red `#FF0000`. Body text contrast stays ≥4.5:1.
- Active theme is the root attribute `data-theme="light"|"dark"` driving the
  CSS variables on every surface, including Login. Preference persists in
  `localStorage["workdata.theme"]` (`'dark'` default; invalid/missing falls
  back to Look B dark; `'light'` uses Look A), applied before first paint to
  avoid a flash. Per browser, not per user or server-side.
- **Settings → Appearance is the only theme control:** **Theme** row with
  Light/Dark buttons, visible text and `aria-pressed`. No theme toggle sits in
  the desktop top bar, phone header or login; Settings persists the choice in
  `workdata.theme`.

## Shell and navigation

Signed-in shell: `GET /api/auth/me` is the only identity source; the UI never
sends `actor_id` or offers an "Acting as" selector. API is the security
boundary; hiding controls is UX only.

### Desktop (`≥ 900px`)

- **Left sidebar:** fills the viewport height with balanced vertical
  distribution (verified ~56% of height used, not crammed at top with a large
  empty bottom) — brand **Work Data** + company name at the top, then group
  labels in order: **AI** (**Ask** `#/ask`, only when `ask_enabled`); **WORK**
  (**Now** `#/`, **All work** `#/work`); **PEOPLE** (**Workers** `#/workers`,
  **Teams** `#/teams`); **OPERATIONS** (**Schedule** `#/schedule`,
  **Notifications** `#/notifications` with unread badge, **Assets**
  `#/assets`); **ADMIN** (admin/manager: **Work types** `#/types`; admin only:
  **Users** `#/admin/users`, **Audit log** `#/admin/audit`, **Context**
  `#/admin/context`, **Config** `#/admin/config`). 44px rows with consistent
  gaps; others never see those entries; direct visits show a clear "admin
  only" message. Active nav
  item: yellow-soft background, yellow-tinted border, semibold. Account button
  stays in the top bar (no sidebar account card and no theme button).
- **Top bar:** slim bar across the top of the main area (beside the sidebar)
  with **+ New** (`#/work/new`, `member`/`admin` only) and the **account
  button** (name or initials) at the top-right. No theme toggle here — theme is
  changed only in Settings → Appearance. The account sheet opens as a
  dropdown/popover anchored under that button, never bottom-left; phone
  equivalents use the same controls.
- **Account sheet:** dialog headed SIGNED IN with signed-in name + role badge,
  **Settings** (→ `#/settings`, closes the sheet) and **Sign out** directly
  below Settings (both desktop and phone; Sign out is not a Settings page).
  Desktop (≥900px) shows only identity + Settings + Sign out; phone (<900px)
  also adds grouped links: **AI** (**Ask**), **PEOPLE** (Workers, Teams),
  **OPERATIONS** (Notifications, Assets) and, for `admin`, **ADMIN** (Users,
  Audit log, Context, Config) — phone-only, since there is no sidebar. Desktop
  dropdown, phone sheet/overlay from the header account button; closes on
  backdrop tap or Escape; phone controls ≥44px.

### Phone (`< 900px`)

- **Sticky top header:** brand row ("Work Data" + company name), **+
  New** quick-add (only `member`/`admin`, links `#/work/new`), the **Ask**
  link (always shown; opens preview mode when AI is off) and the account button (name or initials) opening
  the same account sheet. No theme toggle.
- **Fixed bottom tab bar:** equal tabs **Now**, **All work**, **Schedule** for
  all roles, plus a fourth **Types** tab for `admin`/`manager` only (others see
  three). Labels always visible; active tab uses yellow-soft background and
  yellow-tinted border; each tab ≥44px with safe-area padding so content is
  not covered.
- No sidebar or top bar on phone; Ask, Workers, Teams, Assets, Notifications
  and (admin) Users, Audit log, Context, Config are reachable from the account
  sheet's AI/PEOPLE/OPERATIONS/ADMIN groups. New work is also reachable from
  the All work page header button.

### Roles, routes and history

- Role visibility: `viewer` sees read-only pages with no create/edit/
  transition/run controls; `member` gets item actions, attachments, fields
  editing and **Run schedule** (reads limited to the worker-visible set when
  `workers_see_all` is false: own/team/created work); `manager` can create
  items, add attachments, run schedule, edit work types and recurrence rules,
  and edit people/teams/assets like admin; `admin` also gets Users, Context
  delete, Config export/import and Audit log. Shared views, tag admin and
  other gaps are in [`PLANNED.md`](PLANNED.md). Ask is always visible (preview
  mode when local AI is off); Context detail and admin Context page are built.
- Routes: `#/login`, `#/` Now, `#/work` All work, `#/work/new` New work,
  `#/work/:id` Item detail, `#/schedule`, `#/notifications`, `#/types`
  (admin/manager), `#/admin/users`, `#/admin/audit`, `#/admin/context`,
  `#/admin/config` (admin), `#/workers`, `#/teams`, `#/assets`, `#/ask`,
  `#/context/:id`, `#/settings` (`#/settings/appearance`,
  `#/settings/account`, `#/settings/notifications` and `#/settings/ai`
  admin-only, `#/settings/testing`, `#/settings/about`), `#/change-password`.
  Invalid or out-of-scope ids show a
  clear "not found" with a link back; non-admin admin routes show "admin
  only". `GET /api/types` stays readable by all roles so selects work.
- **Back and scroll:** list views (Now, All work, Schedule) remember scroll
  per route in session state while the app is open. Item detail's back link
  is source-aware: **← Now** when opened from Now (including a Now stat card)
  and **← All work** otherwise (including direct links); returning restores
  that list's filters/hash query and scroll. Browser back and the phone back
  gesture behave the same way.

### Login (`#/login`)

Shown when API returns 401 and no signed-in user exists. Email, password,
**Sign in**; generic red inline "Invalid email or password" (401) or "account
disabled" (403); repeated failures show inline "Too many login attempts — try
again later" (429, honored before password check). No self-registration or
forgot-password link. After sign-in
return to the requested hash route. Phone login card fills the width with
comfortable padding and follows the saved theme (default dark); no theme
toggle here.

## Shared item card

One card component (`frontend/src/card.ts`) renders work items in Now and All
work: type badge, title link to `#/work/:id`, subject when present, priority
badge only for non-normal priority, `N/M steps`, optional `Team · <name>`, state
badge with its label, due chip (overdue/today/later/none), and owner name or
“Unassigned”; **Archived** badge when archived and tag chips linking to All
work filtered by tag. Values are real item data; no estimates.

## Now (`#/`)

- Header **Now** with “Today is <date>.”; filter row: **Owner** (`My work`
  default for `member`, otherwise `Everyone` plus everyone), **Priority** (Any
  priority/High/Normal/Low), **Order** (Due date default / Priority).
- Stat strip labelled “Overview counts”: **Overdue** (“Past due and still
  open”), **Due today** (“Needs doing today”), **Next 7 days** (“Due in the next
  week”), **Open work** (N in progress · N blocked). The first three cards
  scroll to their bucket heading `#bucket-<key> h2` (heading is focusable);
  **Open work** links to All work carrying the current filters. Scoped
  `member`s see only visible work/own team; the header carries a member scope
  hint (“Showing your work and your team's work.” or “Showing your work.”).
- Buckets: **Overdue**, **Due today**, **Next 7 days**, **Unscheduled**; each
  header link carries filters into All work (`view=overdue|today|week|
  unscheduled` plus current owner/priority/order). Empty messages “Nothing is
  overdue.”, “Nothing is due today.”, “Nothing is due in the next 7 days.”,
  “No open work without a due date.” Bucket counts are real totals.

## All work (`#/work`)

- Header **All work**, “Every work item across states, types and owners.”;
  **+ New work** link for non-viewers only. Filters: **State** (Not closed
  default, Overdue, Due today, In progress, Blocked, Done, Cancelled,
  Unscheduled, Archived, All), **Type** (All types + types), **Owner** (My work default
  for `member`, Everyone), **Team** (All teams, each team, **Team queue** =
  `queue=team`, **My team**), **Priority**, **Order** (Due date default /
  Priority), **Tag filter** (All tags + tag names), **Asset** filter when
  opened from an asset link, search
  `q` for title/subject/details + Search. Scoped `member`s see only the
  visible set; team options/Team queue narrow to own team and the header shows
  the member scope hint. Active filters show removable chips
  (e.g. “Next 7 days”) and a **Clear filters** action.
- **Saved views** bar above the filters: **Saved views** select (“Choose a
  saved view…” or “No saved views”), **Save view** (prompts for a name up to
  60 chars) and **Delete view** for the selected view; per-user via
  `/api/saved-views`; inline errors.
- **Select** toggles selection mode (member/admin/manager; checkboxes per
  editable card, **Done selecting**); a **Bulk actions** bar shows selected
  count, **Owner** / **Team** ("no change" default), due date + **Clear due
  date**, add/remove tags inputs, **Apply to selected** (max 100) and
  **Clear selection**; per-item failures list inline after applying, cached
  results marked.
- Filter state lives in the hash query (`state`, `view`, `type_id`, `owner_id`,
  `team_id`, `queue=team`, `priority`, `order`, `q`, `tag`, `archived`) so links,
  back/forward and saved views preserve it. Page size is 50; **Load more (N of
  M)** fetches the next page; count shows “N items”.
- Empty states: “No work matches these filters. Clear filters or create new
  work.” or “No work items yet. Create new work to get started.”; viewer has no
  create button.

## New work (`#/work/new`)

- Back link **← All work**; header **New work**. Viewer sees “Your role can view
  work but not create it.” with **Back to All work**.
- Fields: **Type** (required), **Title** (required, “What needs to be done?”),
  **Subject / location**, **Owner** (Unassigned default), **Due date**,
  **Priority** (Low/Normal default/High), **Checklist preview** (chosen type's
  default steps; “This type has no checklist steps.”; “A photo is required to
  complete this work. Add it on the item page after creating.” for
  `require_photo`), type **Fields** (required marked `*`), **Details**.
- **Create work item** (busy “Creating…”) / **Cancel** back to All work;
  inline validation “Choose a work type.”, “Title is required.”, required-field
  checks; success opens the item detail.

## Item detail (`#/work/:id`)

- Source-aware back link: **← Now** when arrived from Now (including a Now stat
  card), otherwise **← All work**; list scroll/filter origin is restored on
  return. Header badges: type, state, priority, team (when set), then title and
  subject. Unknown or out-of-scope id shows **Work item not found**, the id,
  and a back button (members get the same 404 for items outside their visible
  set).
- Desktop columns: main = Checklist, Photos, Proof of completion (done items
  only), Details, Fields (when the type has fields), Comments, History; side = Why this
  work (only when `source_id`), State actions, Assignment, recurring-rule link
  (“Created by a recurring rule · View schedule”). Phone order: actions →
  assignment → checklist → photos/fields/details/history.
- **Checklist:** `N/M done`; each step checkbox toggles for member/admin on open
  items; step done-by name and step photos when present; “Add photo” per step
  (member/admin, open); viewer cannot tick. Done/cancelled shows “Reopen to edit
  checklist”; no steps shows “No checklist steps for this item.”
- **Tags block:** tag chips, “No tags.” when empty, add-tags input
  (comma-separated) with **Add tags** and suggestion chips from
  `GET /api/tags`; member/admin/manager edit, viewers read-only.
- **Parts card:** parent link (“Part of …”) on children; child parts list with
  state/owner; **Add part** form (title, owner, due date, work type) for
  member/admin/manager; parent Complete disabled until all parts are done. With
  local AI on and the item editable: **Suggest parts with AI** → “Asking AI for
  part suggestions…” → review rows (editable title with `aria-label`
  "Suggested part title", owner select limited to team members, note, remove)
  and **Create these parts**, each created via `POST /api/items/{id}/parts`
  with a **Created** badge; errors inline; nothing written before confirm.
- **Proof / sign-off block** (when `require_signoff`): **Unverified** badge
  until signed off; eligible users (admin/manager/team lead) get optional
  sign-off note + **Sign off** (`POST /api/items/{id}/verify`); verified items
  show **Verified** badge with verifier and note; reopening clears sign-off.
- **Assets / location:** asset badge/name shown and editable via Assignment
  when item is linked from an asset or set on the item.
- **Proof of completion:** proof note or “No proof note recorded.”, completed
  by and timestamp.
- **History:** every event with action label, date/time, detail lines and actor
  (or System); “No history yet.” when empty.

### Photos card

- Heading **Photos** with live count; **Add photo** for `member`/`admin` on open
  items; closed items show “Reopen to change photos”. Empty: “No photos yet.”
  Upload form: file input (`image/jpeg,image/png,image/webp,image/gif`,
  `capture="environment"` for phone camera), optional caption (max 200), step
  selector (`Whole item` or a step label), **Upload photo**. On file selection
  the client prepares the photo: JPEG/PNG/WebP whose longest side exceeds
  1920px or size exceeds 10 MB are downscaled/re-encoded (quality 0.85) before
  upload; GIF and undecodable files stay unchanged, and the form notes the
  resize (dimensions/size) or “resized”.
- Grid shows oldest first; thumbnail buttons open a modal lightbox dialog
  (`aria-modal`, labelled by photo): count, close, previous/next, caption, step
  chip, uploader + time, filename + size; Escape and arrow keys, Tab focus
  trap, backdrop close, focus restored. **Remove** (confirm via API) for
  member/admin on open items.
- Completion gate: when the item has `require_photo` and no attachment,
  Complete is disabled with “A photo is required to complete this work — add
  one in the Photos card.” Server limits (10 MB, 10 per item, closed 409,
  caption 200) show as inline errors.

### Fields card

- Fields are the type's definitions snapshotted onto the item; kinds text,
  textarea, number, select. Display shows values with hints (units, pass range,
  options) and flags required blanks or out-of-range numbers (out-of-range
  values still save and are flagged).
- Members/admins edit inline with **Save fields** enabled only when dirty
  (PATCH `field_values`, partial merge); closed items show “Reopen to change
  fields”; viewers see read-only rows. Completion gate: missing required fields
  disable Complete with “Required fields: <labels>”.

### Comments card

- Heading **Comments**; list oldest first with author name, time and body;
  empty “No comments yet.”; loading “Loading comments…”. `member`/`admin`/
  `manager` see a compose textarea + **Post comment** (empty/too-long errors
  inline); viewers see the list only. Author or `admin`/`manager` can delete
  (confirm “Delete this comment?”); errors stay inline in the card. Comments
  never appear in History or export.

### Why this work (handoff card)

Only rendered when the item has `source_id`: purple title **Why this work**,
handoff kind chip (“From a decision” / “From a commitment” / “From <kind>”),
source title, context snapshot or “No context recorded”, decided-by/date line
when present, **View in Company Integration** only for valid `http(s)` URLs
(new tab, `noopener noreferrer`), and the footer “A snapshot from handoff —
the full record stays in Company Integration.” This is a snapshot, not a live
context detail surface (planned work: `PLANNED.md`).

### State actions and Assignment

- **State actions** (side card): viewer sees “Read-only role”. Buttons follow
  the built state machine — Start (open → in progress), Complete (open/in
  progress → done; optional proof note, disabled with listed reasons until
  pending checklist steps, required photo and required fields are satisfied),
  Block (in progress → blocked; reason required), Resume (blocked → in
  progress, blocked reason shown), Reopen (done/cancelled → open with note),
  Cancel (open/in progress/blocked → cancelled; optional reason), and
  **Archive** (done/cancelled only) / **Unarchive** (`POST .../archive|
  unarchive`; offline shows inline "Archive changes need a connection");
  errors stay inline in the card. Archived items show the **Archived** badge
  and "Archived <time>" note.
- **Assignment** (side card): Team select, Owner select (Unassigned + people),
  Due date input with due chip, Priority select; each change PATCHes immediately
  and rolls back/errors inline on failure. Viewers see read-only values.
  Unowned team-owned items show **Claim task** (PATCH `owner_id` to the linked
  person) for the team lead, active team members when no active lead, and
  admin/manager with a linked person.

## Schedule (`#/schedule`)

- Header **Schedule** explaining it “Creates work items for recurring rules
  that are due today or earlier. Safe to repeat — nothing is duplicated.”
  **Run schedule** (`Run schedule · N due`, “Running…”) is available to
  `member`/`admin`; result lists “Created N items: …” or “Nothing due — no items
  were created for …”.
- **Rules** list cards: title, type badge, Active/Paused badge, subject, owner
  or Unassigned, “Every N days”, next due date with “Due to spawn” marker when
  due, “Spawned N items”. Admin-only **Pause**/**Activate** toggle and **New
  rule** form (Title*, Type*, Subject/location, Owner, Interval days*, Next due
  date*, Details, checklist preview); empty: “No recurring rules yet. Create
  one below.” (admin) or “No recurring rules yet.”

## Types (`#/types`)

- Admin/manager nav/page; non-admin/manager get **Admin only** card (“Only
  admins and managers can view work types.”). Header **Types**. Card grid per type: name, **Photo
  required** badge when `require_photo`, description or “No description”,
  **Default checklist** chips (“No checklist steps”), **Fields** chips (“No
  custom fields”), default recurrence (“Default recurrence: every N days” or
  “Default recurrence: None”). Empty: “No work types yet. Create one below.”
- **New type** form: Name* (e.g. Safety walk), Description, Checklist items
  (one label per line), Default recurrence in days (optional, 1–3650), **Photo
  required to complete** checkbox, and the fields builder: up to 20 fields,
  each with Label*, Key (optional, auto-slug from label, `[a-z][a-z0-9_]*`, ≤40),
  Kind (text/textarea/number/select), Required checkbox, Unit (≤20) or Min/Max
  for numbers, comma-separated unique options (1–20, ≤40 each) for select;
  **Add field** / **Remove**; **Create type**. Required fields gate completion
  on items of that type; fields are snapshotted onto existing items.

## Users (`#/admin/users`)

- Admin-only; non-admins see **Admin only** (“Only admins can manage local
  users.”). Header **Users**, “Local accounts and roles.” Cards: name, role
  badge, Active/Disabled badge, email, created date; controls **Role**,
  **Linked person**, **Enable**/**Disable**, **Reset password** (shows a
  one-time **Generated password** callout with **Copy**). **New user** form:
  Email*, Name*, Role (member default/admin/viewer), Linked person; **Create
  user** → generated password callout (“Copy it now; it will not be shown
  again.”). Empty: “No users yet. Create one below.”

## Workers (`#/workers`)

- Header **Workers**, “People, teams and open work.”; `admin`/`manager` see the
  **Inactive** checkbox (default off; active people only). Cards: name link to
  All work filtered by owner and open, **Inactive** badge when inactive, **No
  login** badge when unlinked, title/team (“No team”), open count and overdue
  count links to filtered All work. Empty: “No people yet.” or “No active
  people.”; loading “Loading workers…”. `admin`/`manager` can add, edit and
  toggle people. Scoped members see only own team/teammates (self when
  teamless) with the hint “Showing your team and teammates.” (or “Showing your
  work.”).

## Teams (`#/teams`)

- Header **Teams**, “Teams, leads and their work.”; `admin`/`manager` see the
  **Inactive** checkbox. Cards: team name link to All work filtered to the team,
  **Inactive** badge, “Lead: <name>” or “No lead — any member can manage”,
  member count, open and overdue counts, and **Team queue** link. Empty: “No
  teams yet.” or “No active teams.”; loading “Loading teams…”. `admin`/`manager`
  can create and edit teams. Scoped members see own team only with the hint
  “Showing your team.”.

## Change password (`#/change-password`)

- Header **Change password** noting “Changing your password signs out all
  sessions, including this one.” Fields: Current password*, New password
  (8–72 characters)*, Confirm new password*; **Save password** (“Saving…”),
  **Cancel** back to Now. Inline errors: “Current password is required.”, “New
  password must be 8–72 characters.”, “New passwords do not match.”, expired
  session. Success shows **Password changed**, signs out every session, and
  links **Go to sign in**.

## Notifications (`#/notifications`)

- Header **Notifications** with subtitle “N unread notifications” or “No unread
  notifications.” and **Mark all read**; sidebar item carries an unread-count
  badge (phone reaches the page from the account sheet OPERATIONS group). Rows show
  kind icon/label, title, body, time and link to the item; **Mark read** per
  row updates the badge; loading, error with Retry, and empty “No notifications
  yet.” / “No unread notifications.” states. Admins configure digest/
  escalation and webhook settings at `#/settings/notifications` (Settings →
  **Notifications**).

## Assets (`#/assets`)

- Header **Assets** (“Locations, equipment and other assets work can be
  attached to.”); tree/list with count links into All work filtered by asset;
  `admin`/`manager` see **Inactive** and add/edit (name, kind, parent, active →
  Deactivate/Activate, **Add asset**/**Save changes**); no delete. Asset label
  view renders QR/label output.

## Audit log (`#/admin/audit`)

- Admin only (**Admin only** card otherwise); header **Audit log**
  (“Administrative changes and sign-ins.”) with kind filter (All kinds,
  Sign-ins, Users, Teams, Config, Export) and pagination; rows show action
  label, actor, entity and time.

## Context (`#/admin/context`)

- Admin only (non-admins see **Admin only** “Only admins can manage imported
  company context.”); header **Imported context** (“Company decisions,
  commitments and updates imported for Ask AI.”). Search box (`title`, summary,
  decided by, source id) + **Search**/clear; rows show title link to
  `#/context/:id`, kind badge, id, summary, source product/source id, decided
  by/date, **View** and **Delete** (confirm “Delete imported context item …?”;
  row-level inline errors; deleted rows show “not found”). Pagination via
  **Load more** with loading/empty/error states.

## Config export/import (`#/admin/config`)

- Admin only (non-admins see **Admin only** “Only admins can export or import
  configuration.”); header **Config export/import** (“Export or import company
  setup as a work-data.config JSON file.”), **Export** downloads the JSON;
  file picker + **Preview import** (dry-run counts/conflicts) then **Apply
  import** (disabled until preview passes; inline status/conflict list).

## Settings page (`#/settings`)

- Settings (`#/settings*`) is its own shell — not a modal and not inside the app
  shell: the main desktop sidebar/top bar and the phone header/tab bar are
  hidden. The settings shell shows a dedicated left settings sidebar:
  **Work Data** (or company) brand/back at top — clicking it exits settings to
  the previous route or `#/` — then **Appearance**, **Account**, **Notifications**
  (admin only), **AI** (admin only), **Testing** (tester only, not while
  impersonating) and **About**; the right pane shows the selected page.
- Pages are normal settings pages, not menus: page title, then sections with
  section titles, labeled rows (label left, value/control right) and inputs;
  edits save in place with inline errors/saved state. Desktop settings cards
  cap at ~720px wide. Phone (<900px): same layout adapted — same routes and
  sections, rows stack full-width with ≥44px targets (Look A/B).
- Clicking a title switches the view at hash sub-routes
  `#/settings/appearance`, `#/settings/account`, `#/settings/notifications`,
  `#/settings/ai`, `#/settings/testing`, `#/settings/about` (default
  `#/settings/account`).
  Opened from the account sheet **Settings** entry or a direct link.
- **Account:** two sections. **Profile:** labeled **Name** text input (editable,
  saved via `PATCH /api/auth/me {name}` — 1–100 chars, inline error, updates
  the signed-in name everywhere), **Email** read-only, **Role** read-only badge.
  **Password:** **Change password** button/link (`#/change-password`).
  **Sign out** is not here — it sits in the account sheet below Settings.
- **Appearance:** **Theme** row with Light/Dark segmented buttons
  (`aria-pressed`), the only theme control; persisted in `workdata.theme`.
- **About:** definition rows — **Product** Work Data, **Company** company name.
- **Notifications** (admin only): digest/escalation/webhook settings and
  **Run digest now**.
- **AI** (admin only): read-only status of local AI and STT — status badges
  Configured / Not configured (preview mode) and help text on config/env
  variables (`WD_AI_*`, `WD_STT_*`; keys never shown; restart after changes).
- **Testing:** switch-user list (active users, current marked, **Switch** per
  user, inline error, “No active users found.”) only when enabled; hidden while
  impersonating (route falls back to Account; the banner is the way back).
- No Work links (Workers/Teams) or Admin/Users links here — they live in the
  desktop sidebar, and on phone only in the account sheet.

## Ask AI and context (`#/ask`, `#/context/:id`)

- **Ask** is always in the desktop sidebar (AI group) and phone header (and
  phone account sheet AI group); it runs on `POST /api/query/ask` when
  `/api/config` reports `ask_enabled` (local `ai` configured), with optional
  **Mic** (only when `stt_enabled`), inline errors and cited answers;
  `#/ask?item=:id` adds an “Ask about this” chip. There is no fixed starter
  question list: opening an empty Ask auto-runs one default question —
  “What should I ask you, and what's the current information?” — once to summarise what
  the user can ask plus their current work. Responses link to items/context;
  nothing is persisted. Ask layout: the conversation thread is a scroll
  container with the composer fixed at the bottom and auto-scroll to the newest
  message. Each conversation allows at most 4 user prompts (the default
  auto-question counts as 1); after 4 the composer is disabled with a note and
  a **New conversation** button clears the thread and starts fresh (auto
  default question when AI is enabled; preview example in preview mode). A
  small "N of 4 questions" counter shows usage. When AI is off, preview mode
  shows the same default question with a labelled example capabilities +
  current-work summary, example Q&A bubbles, the same 4-prompt limit/New
  conversation, and sends nothing (banner “AI preview — not configured yet”;
  a typed question only shows “AI is not configured — this is a preview…”).
- `#/context/:id` shows one imported context record read-only; linked from Ask
  citations/context lists. No Ask answer invents data; 503/504/502 and 400/413
  errors show inline. No stored conversations.

## Offline and PWA

- Installable standalone PWA via `manifest.webmanifest`, `/sw.js`, `/icon.svg`;
  service worker **v2** (`workdata-shell-v2` / `workdata-api-v2`) serves
  navigations, app shell/static assets and cacheable API GET data
  **network-first**: when online it fetches fresh responses and updates the
  cache; offline it falls back to the cache (offline reloads load the cached
  shell; cacheable API without saved data returns 503 JSON). Mutations, auth,
  export and attachment bytes are never cached. When offline
  a banner across the top reads “Offline — showing last saved data” plus queued
  count; cached data stays readable (including a cached read-only view on 401).
- Offline worker actions (step tick, start/block/resume/complete with proof
  text; optionally create) queue locally and show a **Queued (N)** panel with
  per-action status/link and **Retry**; they auto-flush in order on reconnect.
  Failed ops stay visible with inline error text.
- Offline photos (built): while offline the Photo form saves the image plus
  optional caption/step in IndexedDB on this device (**Queue photo**; phone
  file input allows camera capture via `capture="environment"`), shows
  **Queued** photo tiles with remove, counts photos in **Queued (N)**, and
  uploads them in order on reconnect (permanent errors stay inline for retry/
  remove). Photos are resized client-side before upload or queueing
  (JPEG/PNG/WebP over 1920px or 10 MB downscaled/re-encoded, quality 0.85;
  GIF unchanged) and the queued tile/preview uses the resized image.
- Phone and desktop share the same banner/queue behavior; controls ≥44px.

## Testing banner and switch user

- Enabled only when signed in as `is_tester` and `/api/config` `test_mode`.
  A region banner reads “Testing as <name> (<role>)” with **Return to Test**
  (`POST /api/test/return`), shown across the shell. Settings → **Testing**
  shows **SWITCH USER**: active users with the current one marked and
  a **Switch** button per user, error inline; “No active users found.” when
  empty. API routes `/api/test/switch|return|users`. Admin UI for granting
  `is_tester` is not built (`PLANNED.md`).

## Phone shell (`< 900px`)

- Sticky top header: brand “Work Data” + company; **+ New** (`member`/`admin`,
  `#/work/new`), **Ask** (always shown), initials account button (no
  theme toggle). Fixed bottom
  tab bar: **Now**, **All work**, **Schedule** for all roles plus **Types** for
  `admin`/`manager` only; labels always visible, active = yellow-soft background + border,
  safe-area padding, min 44px targets. No sidebar; Ask, Workers, Teams,
  Notifications, Assets and (admin) Users, Audit log, Context, Config live in
  the phone account sheet groups (AI/PEOPLE/OPERATIONS/ADMIN); Settings is its
  own page `#/settings`; Sign out is in the account sheet below Settings;
  Change password lives under Settings → Account → Password.

## Shared, accessibility and testing rules

- Every visible count, badge, due state and history entry comes from the API;
  no placeholder numbers. Loading cards use “Loading …”; failures render inline
  error boxes near the control; empty states explain the next step.
- Touch targets ≥44px on phone (buttons, tabs, checkboxes, links in the sheet);
  desktop controls keep comfortable rows. Focus is visible; dialogs (account
  sheet, lightbox) use `aria-modal`, labels, focus trap, Escape and
  focus restore. Toggles expose `aria-pressed`/native checkboxes; filters and
  icon buttons have `aria-label`s. Status is always conveyed by text, not color
  alone; body contrast ≥4.5:1 in both looks.
- Layout stays glanceable: one screen answers what needs doing, what state it
  is in and why (title, subject, priority, type, step progress, state, due,
  owner/team). Lists remember scroll origin and deep-linkable hash filters.
- Checks: `.opencode/checks.json` holds 9 headless UI checks (`now`,
  `all-work`, `new-work`, `item-detail`, `schedule`, `types`, `login`, `dark`,
  `phone`) driven by `WD_*` env vars; backend suite has 236 tests
  (`def test_` count). Run `harness_visual_check` / `make test` after UI
  changes.

Planned or not-built UI slices (additional testing/admin controls, wider
manager/Teams follow-ups) are tracked in [`PLANNED.md`](PLANNED.md).
