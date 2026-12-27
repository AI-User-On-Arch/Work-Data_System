<!-- evals: review_after=14 low_limit=4 cleanup_every=50 cleanup_count=2 evals_since_cleanup=23 new_since_review=8 -->
# Project evals

<!-- active:start -->

## E-0001 · 2026-12-26 23:05 · normal · system · implementation
System: frontend
Functionality: medium
Security: high
Caveat: Verified by strict tsc build only; live sign-off flow (Unverified/Verified badges, Sign off POST verify, PATCH types toggle, history verified event) is unconfirmed against the in-progress backend/in a browser. Assumed /api/items/{id}/verify returns updated item and PATCH /api/types/{id} accepts {require_signoff}.

## E-0004 · 2026-12-26 23:14 · normal · system · check
System: sign-off verification
Functionality: high
Security: low
Caveat: Backend allows any member (no team required) to verify team-less items via API, while UI hides Sign off for non-team-lead members; verified live with worker2 self-verifying own team-less item (200).

## E-0005 · 2026-12-26 23:14 · normal · system · implementation
System: frontend
Functionality: medium
Security: high
Caveat: QR encoder/URL label was cross-checked against local qrencode for versions 1-10 (all matrices matched at some mask; chosen mask may differ) and strict tsc/sw precache checks pass; live Assets CRUD, work asset filter, new-work/detail asset selects and print layout are unconfirmed without the in-progress backend/browser. Assumed /api/assets shapes per §11 and added #/assets/:id/label; #/assets/:id detail route not added (rows link to #/work?asset_id=).

## E-0008 · 2026-12-26 23:30 · normal · system · implementation
System: frontend
Functionality: medium
Security: high
Caveat: Verified by strict tsc build and sw.js precache/syntax only; live tags/New work/saved views/bulk selection/archive flows are unconfirmed without the in-progress 0019/0020 backend or browser. Assumed tags arrays on create/PATCH, {views} GET and {view} POST saved-views, {results,updated} bulk, and WorkItem responses for archive/unarchive; all non-viewer items are selectable (server per-item errors shown inline); no asset_id in saved view params per §12 whitelist.

## E-0009 · 2026-12-26 23:33 · normal · system · implementation
System: frontend
Functionality: medium
Security: high
Caveat: Verified by strict tsc build and sw.js precache/syntax only; live export download, file/paste import, dry-run/conflict/apply and 400/403/409 paths are unconfirmed without the in-progress backend/browser. Assumed GET /api/admin/config-export blob/JSON and POST /api/admin/config-import {dry_run,config} -> {ok,counts,conflicts}; Apply requires a passing preview with no conflicts and uses window.confirm.

## E-0013 · 2026-12-26 23:35 · normal · system · implementation
System: frontend
Functionality: medium
Security: high
Caveat: Self-review fixes verified by strict tsc build only; live saved-view/bulk/permission flows remain unconfirmed against the in-progress §12 backend. Bulk selectability now mirrors backend team rules for members; API response shapes for saved views still allow {views}/{saved_views}/array and {view}/{saved_view}.

## E-0014 · 2026-12-26 23:38 · normal · system · implementation
System: frontend
Functionality: medium
Security: high
Caveat: Verified by strict tsc build, sw.js precache sync and contract reading against backend/app/main.py, notifications.py and tests/test_notifications.py; live browser flows (load, save validation errors, digest summary) remain unconfirmed. Backend restricts GET/PATCH config and run-digest to admin (manager 403 in tests), so the Settings tab and Notifications link are admin-only rather than admin/manager.

## E-0015 · 2026-12-26 23:43 · normal · system · implementation
System: frontend
Functionality: medium
Security: high
Caveat: Verified by strict tsc build, sw.js syntax/precache sync and contract reading against backend/app/work.py and main.py; live browser/IndexedDB offline queue, reconnect multipart flush and failed-tile removal remain unconfirmed without a GUI run. Client-side type/size/count limits use 10 MB, 10 per item and the four server MIME types; permanent failures are 4xx except 401/408/429.

<!-- active:end -->

## Resolved

<!-- archived:start -->

### E-0002 · high · 2026-12-26 23:09
Original: 2026-12-26 23:09 · normal · system · implementation
Entry E-0002 · 2026-12-26 23:09 · normal · system · implementation
System: Work_Data proof and verifier sign-off
Functionality: high
Security: high

### E-0003 · high · 2026-12-26 23:09
Original: 2026-12-26 23:09 · normal · system · check
Entry E-0003 · 2026-12-26 23:09 · normal · system · check
System: Work_Data proof and verifier sign-off
Functionality: high
Security: high

### E-0006 · high · 2026-12-26 23:18
Original: 2026-12-26 23:18 · normal · system · implementation
Entry E-0006 · 2026-12-26 23:18 · normal · system · implementation
System: Work_Data assets and locations
Functionality: high
Security: high

### E-0007 · high · 2026-12-26 23:18
Original: 2026-12-26 23:18 · normal · system · check
Entry E-0007 · 2026-12-26 23:18 · normal · system · check
System: Work_Data assets and locations
Functionality: high
Security: high

### E-0010 · high · 2026-12-26 23:33
Original: 2026-12-26 23:33 · normal · system · implementation
Entry E-0010 · 2026-12-26 23:33 · normal · system · implementation
System: Work_Data query AI planner
Functionality: high
Security: high

### E-0011 · high · 2026-12-26 23:33
Original: 2026-12-26 23:33 · normal · system · check
Entry E-0011 · 2026-12-26 23:33 · normal · system · check
System: Work_Data query AI planner
Functionality: high
Security: high

### E-0012 · high · 2026-12-26 23:33
Original: 2026-12-26 23:33 · normal · system · check
Entry E-0012 · 2026-12-26 23:33 · normal · system · check
System: assets verification
Functionality: high
Security: high

### E-0016 · high · 2026-12-27 11:53
Original: 2026-12-27 11:53 · normal · system · implementation
Entry E-0016 · 2026-12-27 11:53 · normal · system · implementation
System: frontend
Functionality: high
Security: high
Caveat: Checked against backend main.py/work.py/ask.py/notifications.py statically; no live end-to-end run against the API.

### E-0017 · high · 2026-12-27 12:00
Original: 2026-12-27 12:00 · normal · system · implementation
Entry E-0017 · 2026-12-27 12:00 · normal · system · implementation
System: frontend
Functionality: high
Security: high
Caveat: Resize logic verified by tsc only; not exercised in a live browser session.

### E-0018 · high · 2026-12-27 12:01
Original: 2026-12-27 12:01 · normal · system · implementation
Entry E-0018 · 2026-12-27 12:01 · normal · system · implementation
System: frontend
Functionality: high
Security: high
Caveat: Wired statically against backend query_ai.py; not exercised against a live local AI endpoint.

### E-0019 · high · 2026-12-27 12:13
Original: 2026-12-27 12:13 · normal · system · implementation
Entry E-0019 · 2026-12-27 12:13 · normal · system · implementation
System: frontend
Functionality: high
Security: high
Caveat: SW network-first and member scoping UI verified by static build only; not exercised against the updated backend/live browser.

### E-0020 · high · 2026-12-27 12:14
Original: 2026-12-27 12:14 · normal · system · implementation
Entry E-0020 · 2026-12-27 12:14 · normal · system · implementation
System: frontend
Functionality: high
Security: high
Caveat: Sidebar/sheet layout verified by tsc build only; live visual not captured.

### E-0021 · high · 2026-12-27 12:15
Original: 2026-12-27 12:15 · normal · system · implementation
Entry E-0021 · 2026-12-27 12:15 · normal · system · implementation
System: frontend
Functionality: high
Security: high
Caveat: Auto-send checked by tsc only; not run against a configured local AI endpoint.

### E-0022 · high · 2026-12-27 12:21
Original: 2026-12-27 12:21 · normal · system · implementation
Entry E-0022 · 2026-12-27 12:21 · normal · system · implementation
System: frontend
Functionality: high
Security: high
Caveat: Scroll container and 4-prompt limit verified by tsc only; not exercised in a live browser.

### E-0023 · high · 2026-12-27 14:59
Original: 2026-12-27 14:59 · normal · system · implementation
Entry E-0023 · 2026-12-27 14:59 · normal · system · implementation
System: frontend
Functionality: high
Security: high

<!-- archived:end -->
