import { api, query } from "../api.js";
import { itemCard } from "../card.js";
import { clear, el, errorBox } from "../dom.js";
import { plural, todayStr } from "../format.js";
import {
  memberScopeHint,
  memberScopedView,
  myTeamId,
  scopedTeams,
  state,
} from "../state.js";
import type { BulkResponse, ItemList, SavedView, WorkItem } from "../types.js";
import { parseTagInput, validateTags } from "../tags.js";

const STATUSES: { value: string; label: string }[] = [
  { value: "open", label: "Not closed" },
  { value: "overdue", label: "Overdue" },
  { value: "today", label: "Due today" },
  { value: "in_progress", label: "In progress" },
  { value: "blocked", label: "Blocked" },
  { value: "done", label: "Done" },
  { value: "cancelled", label: "Cancelled" },
  { value: "unscheduled", label: "Unscheduled" },
  { value: "all", label: "All" },
  { value: "archived", label: "Archived" },
];

const VIEW_VALUES = new Set(["open", "overdue", "today", "week", "unscheduled", "done", "cancelled", "all"]);
const STATE_VALUES = new Set(["in_progress", "blocked"]);
const PRIORITY_VALUES = new Set(["low", "normal", "high"]);

interface Filters {
  status: string;
  typeId: string;
  ownerId: string;
  priority: string;
  order: string;
  q: string;
  teamId: string;
  teamQueue: boolean;
  assetId: string;
  tag: string;
}

const PENDING_LIST_SCROLL_KEY = "workdata.pendingListScroll";

function restorePendingListScroll(): void {
  let raw: string | null = null;
  try {
    raw = window.sessionStorage.getItem(PENDING_LIST_SCROLL_KEY);
  } catch {
    return;
  }
  if (!raw) return;
  try {
    window.sessionStorage.removeItem(PENDING_LIST_SCROLL_KEY);
  } catch {
    // Ignore storage failures; scroll restore is best-effort.
  }
  try {
    const parsed = JSON.parse(raw) as { hash?: unknown; scrollY?: unknown };
    if (parsed.hash !== window.location.hash) return;
    if (typeof parsed.scrollY !== "number" || !Number.isFinite(parsed.scrollY)) return;
    window.scrollTo(0, Math.max(0, parsed.scrollY));
  } catch {
    // Malformed stored value; stay at the top.
  }
}

function parseFilters(params: URLSearchParams): Filters {
  const stateParam = params.get("state");
  const viewParam = params.get("view");
  let status = "open";
  const archivedParam = params.get("archived");
  if (
    archivedParam === "1" ||
    archivedParam === "true" ||
    viewParam === "archived"
  ) {
    status = "archived";
  }
  else if (stateParam && STATE_VALUES.has(stateParam)) status = stateParam;
  else if (viewParam && VIEW_VALUES.has(viewParam)) status = viewParam;
  const priorityParam = params.get("priority");
  const orderParam = params.get("order");
  const teamQueue = params.get("queue") === "team";
  const teamRaw = params.get("team_id");
  const teamDefault = state.user?.role === "member" ? myTeamId() : "";
  const teamId = teamRaw !== null ? teamRaw : teamQueue ? "" : teamDefault;
  const ownerRaw = params.get("owner_id");
  const selfPersonId =
    state.user?.role === "member" && !teamQueue ? (state.user.person_id ?? "") : "";
  return {
    status,
    typeId: params.get("type_id") ?? "",
    ownerId: ownerRaw !== null ? ownerRaw : selfPersonId,
    priority: priorityParam && PRIORITY_VALUES.has(priorityParam) ? priorityParam : "",
    order: orderParam === "priority" ? "priority" : "due",
    q: params.get("q") ?? "",
    teamId,
    teamQueue,
    assetId: params.get("asset_id") ?? "",
    tag: params.get("tag") ?? "",
  };
}

function readHashFilters(): Filters {
  const raw = window.location.hash.replace(/^#/, "");
  const qIndex = raw.indexOf("?");
  return parseFilters(new URLSearchParams(qIndex >= 0 ? raw.slice(qIndex + 1) : ""));
}

function statusParams(status: string): Record<string, string> {
  switch (status) {
    case "overdue":
      return { view: "overdue" };
    case "today":
      return { view: "today" };
    case "week":
      return { view: "week" };
    case "unscheduled":
      return { view: "unscheduled" };
    case "in_progress":
      return { state: "in_progress" };
    case "blocked":
      return { state: "blocked" };
    case "done":
      return { view: "done" };
    case "cancelled":
      return { view: "cancelled" };
    case "all":
      return { view: "all" };
    case "archived":
      return {};
    case "open":
    default:
      return { view: "open" };
  }
}

export function renderWork(container: HTMLElement): void {
  const filters: Filters = readHashFilters();
  let items: WorkItem[] = [];
  let total = 0;
  let loading = true;
  let loadingMore = false;
  let error = "";
  let moreError = "";
  let requestId = 0;
  const limit = 50;

  let tagSuggestions: string[] = [];
  let savedViews: SavedView[] = [];
  let savedViewId = "";
  let keepSavedSelection = false;
  let viewsError = "";
  let viewsBusy = false;
  let savingView = false;

  let bulkMode = false;
  const selectedIds = new Set<string>();
  let bulkBusy = false;
  let bulkError = "";
  let bulkApplied = false;
  let bulkResults: BulkResponse["results"] = [];
  let bulkTitles: Record<string, string> = {};
  let bulkOwner = "";
  let bulkTeam = "";
  let bulkDue = "";
  let bulkClearDue = false;
  let bulkAddTags = "";
  let bulkRemoveTags = "";

  const selfPersonId = state.user?.person_id ?? "";
  const role = state.user?.role ?? "";
  const canBulk = role === "member" || role === "admin" || role === "manager";

  function canBulkEdit(item: WorkItem): boolean {
    if (role === "viewer") return false;
    if (role === "admin" || role === "manager") return true;
    if (role !== "member") return false;
    if (!item.team_id) return true;
    const team = state.teams.find((entry) => entry.id === item.team_id);
    if (!team) return false;
    const personId = state.user?.person_id ?? "";
    const hasActiveLead = Boolean(
      team.lead_id && state.people.some((person) => person.id === team.lead_id),
    );
    if (hasActiveLead) return personId !== "" && personId === team.lead_id;
    const actor = state.people.find((person) => person.id === personId);
    return Boolean(actor && actor.team_id === item.team_id);
  }

  function syncHash(): void {
    const params = new URLSearchParams();
    if (filters.status === "archived") {
      params.set("archived", "1");
    } else if (filters.status === "in_progress" || filters.status === "blocked") {
      params.set("state", filters.status);
    } else if (filters.status !== "open") {
      params.set("view", filters.status);
    }
    if (filters.typeId) params.set("type_id", filters.typeId);
    if (filters.ownerId && !filters.teamQueue) params.set("owner_id", filters.ownerId);
    if (filters.teamId) params.set("team_id", filters.teamId);
    if (filters.teamQueue) params.set("queue", "team");
    if (filters.priority) params.set("priority", filters.priority);
    if (filters.order !== "due") params.set("order", filters.order);
    if (filters.q) params.set("q", filters.q);
    if (filters.assetId) params.set("asset_id", filters.assetId);
    if (filters.tag) params.set("tag", filters.tag);
    const qs = params.toString();
    const next = `#/work${qs ? `?${qs}` : ""}`;
    if (window.location.hash !== next) {
      window.history.replaceState(null, "", next);
    }
  }

  function hasActiveFilters(): boolean {
    return (
      filters.status !== "open" ||
      filters.typeId !== "" ||
      filters.ownerId !== "" ||
      filters.priority !== "" ||
      filters.order !== "due" ||
      filters.q !== "" ||
      filters.teamId !== "" ||
      filters.teamQueue ||
      filters.assetId !== "" ||
      filters.tag !== ""
    );
  }

  function filtersToViewParams(): Record<string, string> {
    const out: Record<string, string> = {};
    if (filters.status === "archived") out.archived = "1";
    else if (filters.status === "in_progress" || filters.status === "blocked") {
      out.state = filters.status;
    } else if (filters.status !== "open") out.view = filters.status;
    if (filters.typeId) out.type_id = filters.typeId;
    if (filters.ownerId && !filters.teamQueue) out.owner_id = filters.ownerId;
    if (filters.teamId) out.team_id = filters.teamId;
    if (filters.teamQueue) out.queue = "team";
    if (filters.priority) out.priority = filters.priority;
    if (filters.order !== "due") out.order = filters.order;
    if (filters.q) out.q = filters.q;
    if (filters.tag) out.tag = filters.tag;
    return out;
  }

  async function fetchSavedViews(): Promise<void> {
    try {
      const data = await api<
        { views?: SavedView[]; saved_views?: SavedView[] } | SavedView[]
      >("GET", "/api/saved-views");
      const list = Array.isArray(data)
        ? data
        : data?.views ?? data?.saved_views ?? [];
      savedViews = Array.isArray(list) ? list : [];
      viewsError = "";
      if (savedViewId && !savedViews.some((view) => view.id === savedViewId)) {
        savedViewId = "";
      }
    } catch (err) {
      viewsError = err instanceof Error ? err.message : String(err);
    }
  }

  function viewQueryObject(view: SavedView): Record<string, string> {
    let raw: unknown = view.query_params;
    if (typeof raw === "string") {
      try {
        raw = JSON.parse(raw);
      } catch {
        raw = null;
      }
    }
    const out: Record<string, string> = {};
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out;
    const allowed = [
      "view", "state", "type_id", "owner_id", "team_id", "queue",
      "priority", "order", "q", "tag", "archived",
    ];
    for (const key of allowed) {
      const value = (raw as Record<string, unknown>)[key];
      if (typeof value === "string" && value !== "") out[key] = value;
      else if (typeof value === "number" || typeof value === "boolean") out[key] = String(value);
      else if (Array.isArray(value) && typeof value[0] === "string" && value[0] !== "") {
        out[key] = value[0];
      }
    }
    return out;
  }

  function applySavedView(view: SavedView): void {
    savedViewId = view.id;
    keepSavedSelection = true;
    const parsed = parseFilters(new URLSearchParams(viewQueryObject(view)));
    filters.status = parsed.status;
    filters.typeId = parsed.typeId;
    filters.ownerId = parsed.ownerId;
    filters.priority = parsed.priority;
    filters.order = parsed.order;
    filters.q = parsed.q;
    filters.teamId = parsed.teamId;
    filters.teamQueue = parsed.teamQueue;
    filters.assetId = parsed.assetId;
    filters.tag = parsed.tag;
    void load();
  }

  async function saveCurrentView(): Promise<void> {
    if (savingView) return;
    const raw = window.prompt("Name this saved view (up to 60 characters):");
    if (raw === null) return;
    const name = raw.trim();
    if (!name) {
      viewsError = "View name is required.";
      render();
      return;
    }
    if (name.length > 60) {
      viewsError = "View name must be 60 characters or fewer.";
      render();
      return;
    }
    savingView = true;
    viewsError = "";
    render();
    try {
      const res = await api<
        SavedView | { view?: SavedView; saved_view?: SavedView }
      >("POST", "/api/saved-views", { name, query_params: filtersToViewParams() });
      const created =
        res && typeof res === "object" && "view" in res && res.view
          ? res.view
          : res && typeof res === "object" && "saved_view" in res && res.saved_view
            ? res.saved_view
            : (res as SavedView | null);
      await fetchSavedViews();
      if (created && created.id) savedViewId = created.id;
      else {
        const found = savedViews.find((view) => view.name === name);
        if (found) savedViewId = found.id;
      }
    } catch (err) {
      viewsError = err instanceof Error ? err.message : String(err);
    } finally {
      savingView = false;
      render();
    }
  }

  async function deleteSavedView(): Promise<void> {
    const view = savedViews.find((entry) => entry.id === savedViewId);
    if (!view || viewsBusy) return;
    if (!window.confirm(`Delete saved view "${view.name}"?`)) return;
    viewsBusy = true;
    viewsError = "";
    render();
    try {
      await api<unknown>("DELETE", `/api/saved-views/${encodeURIComponent(view.id)}`);
      savedViewId = "";
      await fetchSavedViews();
    } catch (err) {
      viewsError = err instanceof Error ? err.message : String(err);
    } finally {
      viewsBusy = false;
      render();
    }
  }

  async function loadTags(): Promise<void> {
    try {
      const data = await api<{ tags?: { name: string }[] }>("GET", "/api/tags");
      const names = (data?.tags ?? [])
        .map((tag) => tag.name)
        .filter((name) => typeof name === "string" && name.length > 0);
      if (filters.tag && !names.includes(filters.tag)) names.push(filters.tag);
      tagSuggestions = names.sort();
    } catch {
      // Suggestions are best-effort.
      if (filters.tag) tagSuggestions = [filters.tag];
    }
  }

  function bulkChangePayload(): { changes?: Record<string, unknown>; error?: string } {
    const changes: Record<string, unknown> = {};
    if (bulkOwner !== "") changes.owner_id = bulkOwner === "__none__" ? null : bulkOwner;
    if (bulkTeam !== "") changes.team_id = bulkTeam === "__none__" ? null : bulkTeam;
    if (bulkClearDue) changes.due_on = null;
    else if (bulkDue) changes.due_on = bulkDue;
    const add = parseTagInput(bulkAddTags);
    const remove = parseTagInput(bulkRemoveTags);
    const tagErr = validateTags(add) || validateTags(remove);
    if (tagErr) return { error: tagErr };
    if (add.length > 0) changes.add_tags = add;
    if (remove.length > 0) changes.remove_tags = remove;
    if (Object.keys(changes).length === 0) return { error: "Choose at least one change first." };
    return { changes };
  }

  async function applyBulk(): Promise<void> {
    if (bulkBusy) return;
    if (selectedIds.size === 0) {
      bulkError = "Select at least one item.";
      render();
      return;
    }
    if (selectedIds.size > 100) {
      bulkError = "Select at most 100 items at a time.";
      render();
      return;
    }
    const payload = bulkChangePayload();
    if (payload.error || !payload.changes) {
      bulkError = payload.error ?? "Choose a change.";
      render();
      return;
    }
    bulkBusy = true;
    bulkError = "";
    render();
    const ids = Array.from(selectedIds);
    const titles: Record<string, string> = {};
    for (const item of items) {
      if (selectedIds.has(item.id)) titles[item.id] = item.title;
    }
    try {
      const res = await api<BulkResponse>("POST", "/api/items/bulk", {
        ids,
        changes: payload.changes,
      });
      bulkResults = Array.isArray(res?.results) ? res.results : [];
      bulkTitles = titles;
      bulkApplied = true;
      selectedIds.clear();
      bulkOwner = "";
      bulkTeam = "";
      bulkDue = "";
      bulkClearDue = false;
      bulkAddTags = "";
      bulkRemoveTags = "";
      await load();
    } catch (err) {
      bulkError = err instanceof Error ? err.message : String(err);
    } finally {
      bulkBusy = false;
      render();
    }
  }

  function renderBulkReport(): HTMLElement | null {
    const results = bulkResults ?? [];
    if (!bulkApplied || results.length === 0) return null;
    const failures = results.filter((entry) => !entry.ok);
    const successes = results.filter((entry) => entry.ok).length;
    const head =
      failures.length === 0
        ? `Updated ${successes} item${successes === 1 ? "" : "s"}.`
        : `Updated ${successes} of ${results.length}; ${failures.length} failed.`;
    return el(
      "div",
      { class: "card bulk-report", role: "status" },
      el(
        "div",
        { class: "bulk-report-head" },
        el(
          "span",
          { class: failures.length ? "inline-message inline-warn" : "inline-message inline-ok" },
          head,
        ),
        el(
          "button",
          {
            class: "btn btn-quiet",
            type: "button",
            onclick: () => {
              bulkResults = [];
              bulkApplied = false;
              bulkTitles = {};
              render();
            },
          },
          "Dismiss",
        ),
      ),
      failures.length > 0
        ? el(
            "ul",
            { class: "bulk-report-list" },
            failures.map((entry) =>
              el(
                "li",
                null,
                `${bulkTitles[entry.id] || entry.id}: ${entry.error || "Could not update"}`,
              ),
            ),
          )
        : null,
    );
  }

  function renderBulkBar(): HTMLElement {
    const editableItems = items.filter((item) => canBulkEdit(item));
    const allSelected =
      editableItems.length > 0 && editableItems.every((item) => selectedIds.has(item.id));
    const ownerSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Bulk owner",
        disabled: bulkBusy,
        onchange: (event: Event) => {
          bulkOwner = (event.target as HTMLSelectElement).value;
        },
      },
      el("option", { value: "", selected: bulkOwner === "" }, "Owner: no change"),
      el("option", { value: "__none__", selected: bulkOwner === "__none__" }, "Unassigned"),
      state.people.map((person) =>
        el("option", { value: person.id, selected: bulkOwner === person.id }, person.name),
      ),
    );
    const teamSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Bulk team",
        disabled: bulkBusy,
        onchange: (event: Event) => {
          bulkTeam = (event.target as HTMLSelectElement).value;
        },
      },
      el("option", { value: "", selected: bulkTeam === "" }, "Team: no change"),
      el("option", { value: "__none__", selected: bulkTeam === "__none__" }, "No team"),
      scopedTeams().map((team) =>
        el("option", { value: team.id, selected: bulkTeam === team.id }, team.name),
      ),
    );
    const dueInput = el("input", {
      class: "input",
      type: "date",
      "aria-label": "Bulk due date",
      value: bulkDue,
      disabled: bulkBusy || bulkClearDue,
      oninput: (event: Event) => {
        bulkDue = (event.target as HTMLInputElement).value;
      },
    });
    const clearDue = el("input", {
      type: "checkbox",
      checked: bulkClearDue,
      disabled: bulkBusy,
      onchange: (event: Event) => {
        bulkClearDue = (event.target as HTMLInputElement).checked;
        render();
      },
    });
    const addTags = el("input", {
      class: "input",
      type: "text",
      placeholder: "add tags (comma-separated)",
      "aria-label": "Add tags to selected items",
      value: bulkAddTags,
      disabled: bulkBusy,
      oninput: (event: Event) => {
        bulkAddTags = (event.target as HTMLInputElement).value;
      },
    });
    const removeTags = el("input", {
      class: "input",
      type: "text",
      placeholder: "remove tags (comma-separated)",
      "aria-label": "Remove tags from selected items",
      value: bulkRemoveTags,
      disabled: bulkBusy,
      oninput: (event: Event) => {
        bulkRemoveTags = (event.target as HTMLInputElement).value;
      },
    });
    return el(
      "section",
      { class: "card bulk-bar", "aria-label": "Bulk actions" },
      el(
        "div",
        { class: "bulk-bar-head" },
        el("strong", { class: "bulk-count" }, `${selectedIds.size} selected`),
        el(
          "label",
          { class: "check-label bulk-select-all" },
          el("input", {
            type: "checkbox",
            checked: allSelected,
            disabled: bulkBusy || editableItems.length === 0,
            onchange: (event: Event) => {
              const checked = (event.target as HTMLInputElement).checked;
              if (checked) editableItems.forEach((item) => selectedIds.add(item.id));
              else selectedIds.clear();
              render();
            },
          }),
          `Select all on page (${editableItems.length})`,
        ),
        el(
          "button",
          {
            class: "btn btn-quiet",
            type: "button",
            disabled: bulkBusy,
            onclick: () => {
              selectedIds.clear();
              render();
            },
          },
          "Clear selection",
        ),
      ),
      el(
        "div",
        { class: "bulk-controls" },
        ownerSelect,
        teamSelect,
        el("div", { class: "bulk-due" }, dueInput),
        el("label", { class: "check-label bulk-clear-due" }, clearDue, "Clear due date"),
        addTags,
        removeTags,
      ),
      bulkError ? errorBox(bulkError) : null,
      el(
        "div",
        { class: "bulk-actions-row" },
        el(
          "button",
          {
            class: "btn btn-primary",
            type: "button",
            disabled: bulkBusy || selectedIds.size === 0,
            onclick: () => {
              void applyBulk();
            },
          },
          bulkBusy ? "Applying…" : "Apply to selected",
        ),
      ),
    );
  }

  function render(): void {
    clear(container);
    const page = el("div", { class: "page" });

    const scopeHint = memberScopeHint("work");
    page.appendChild(
      el(
        "header",
        { class: "page-header with-action" },
        el("div", null,
          el("h1", null, "All work"),
          el("p", { class: "page-sub" }, "Every work item across states, types and owners."),
          scopeHint
            ? el("p", { class: "muted small member-scope-hint" }, scopeHint)
            : null,
        ),
        state.user?.role !== "viewer"
          ? el("a", { class: "btn btn-primary work-add-cta", href: "#/work/new" }, "+ New work")
          : null,
      ),
    );

    const statusSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "State filter",
        onchange: (event: Event) => {
          filters.status = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      STATUSES.map((status) =>
        el("option", { value: status.value, selected: status.value === filters.status }, status.label),
      ),
    );

    const typeSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Type filter",
        onchange: (event: Event) => {
          filters.typeId = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      el("option", { value: "", selected: filters.typeId === "" }, "All types"),
      state.types.map((type) =>
        el("option", { value: type.id, selected: type.id === filters.typeId }, type.name),
      ),
    );

    const ownerSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Owner filter",
        onchange: (event: Event) => {
          filters.ownerId = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      selfPersonId
        ? el(
            "option",
            { value: selfPersonId, selected: selfPersonId === filters.ownerId },
            "My work",
          )
        : null,
      el("option", { value: "", selected: filters.ownerId === "" }, "Everyone"),
      state.people.map((person) =>
        el(
          "option",
          {
            value: person.id,
            selected: person.id === filters.ownerId && person.id !== selfPersonId,
          },
          person.name,
        ),
      ),
    );

    const prioritySelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Priority filter",
        onchange: (event: Event) => {
          filters.priority = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      el("option", { value: "", selected: filters.priority === "" }, "Any priority"),
      el("option", { value: "high", selected: filters.priority === "high" }, "High"),
      el("option", { value: "normal", selected: filters.priority === "normal" }, "Normal"),
      el("option", { value: "low", selected: filters.priority === "low" }, "Low"),
    );

    const orderSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Order work",
        onchange: (event: Event) => {
          filters.order = (event.target as HTMLSelectElement).value === "priority" ? "priority" : "due";
          void load();
        },
      },
      el("option", { value: "due", selected: filters.order === "due" }, "Due date"),
      el("option", { value: "priority", selected: filters.order === "priority" }, "Priority"),
    );

    const scoped = memberScopedView();
    const myTeam = myTeamId();
    const teams = scopedTeams();
    const showTeamQueue = !scoped || myTeam !== "" || filters.teamQueue;
    const teamValue = filters.teamQueue
      ? filters.teamId
        ? `queue:${filters.teamId}`
        : "queue"
      : !filters.teamId
        ? "all"
        : myTeam && filters.teamId === myTeam
          ? "my"
          : `team:${filters.teamId}`;
    const queueOptionValue = filters.teamQueue && filters.teamId ? `queue:${filters.teamId}` : "queue";
    const teamSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Team filter",
        onchange: (event: Event) => {
          const value = (event.target as HTMLSelectElement).value;
          if (value === "queue" || value.startsWith("queue:")) {
            filters.teamQueue = true;
            filters.teamId = value.startsWith("queue:") ? value.slice(6) : "";
            filters.ownerId = "";
          } else {
            filters.teamQueue = false;
            if (value === "all") filters.teamId = "";
            else if (value === "my") filters.teamId = myTeam;
            else if (value.startsWith("team:")) filters.teamId = value.slice(5);
            else filters.teamId = "";
          }
          void load();
        },
      },
      el("option", { value: "all", selected: teamValue === "all" }, "All teams"),
      myTeam ? el("option", { value: "my", selected: teamValue === "my" }, "My team") : null,
      teams.map((team) =>
        el(
          "option",
          { value: `team:${team.id}`, selected: teamValue === `team:${team.id}` },
          team.name,
        ),
      ),
      showTeamQueue
        ? el(
            "option",
            { value: queueOptionValue, selected: teamValue === queueOptionValue },
            "Team queue",
          )
        : null,
    );

    const searchInput = el("input", {
      class: "input search-input",
      type: "search",
      placeholder: "Search title, subject or details",
      "aria-label": "Search work",
      value: filters.q,
      onkeydown: (event: KeyboardEvent) => {
        if (event.key === "Enter") {
          event.preventDefault();
          filters.q = searchInput.value.trim();
          void load();
        }
      },
    });

    const applySearch = (): void => {
      filters.q = searchInput.value.trim();
      void load();
    };

    const tagNames = tagSuggestions.slice();
    if (filters.tag && !tagNames.includes(filters.tag)) tagNames.push(filters.tag);
    tagNames.sort();
    const tagSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Tag filter",
        onchange: (event: Event) => {
          filters.tag = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      el("option", { value: "", selected: filters.tag === "" }, "All tags"),
      tagNames.map((name) =>
        el("option", { value: name, selected: name === filters.tag }, name),
      ),
    );

    page.appendChild(
      el(
        "div",
        { class: "filter-bar card" },
        el("div", { class: "search-row" },
          searchInput,
          el("button", { class: "btn", type: "button", onclick: applySearch }, "Search"),
        ),
        el("div", { class: "select-row" },
          el("label", { class: "field-inline" }, el("span", { class: "field-label" }, "State"), statusSelect),
          el("label", { class: "field-inline" }, el("span", { class: "field-label" }, "Type"), typeSelect),
          el("label", { class: "field-inline" }, el("span", { class: "field-label" }, "Tag"), tagSelect),
          el("label", { class: "field-inline" }, el("span", { class: "field-label" }, "Owner"), ownerSelect),
          el("label", { class: "field-inline" }, el("span", { class: "field-label" }, "Team"), teamSelect),
          el("label", { class: "field-inline" }, el("span", { class: "field-label" }, "Priority"), prioritySelect),
          el("label", { class: "field-inline" }, el("span", { class: "field-label" }, "Order"), orderSelect),
          filters.status === "week"
            ? el(
                "button",
                {
                  type: "button",
                  class: "filter-chip",
                  "aria-label": "Next 7 days filter — clear",
                  title: "Clear Next 7 days filter",
                  onclick: () => {
                    filters.status = "open";
                    void load();
                  },
                },
                "Next 7 days",
                el("span", { class: "filter-chip-x", "aria-hidden": "true" }, "×"),
              )
            : null,
          filters.assetId
            ? el(
                "button",
                {
                  type: "button",
                  class: "filter-chip",
                  "aria-label": "Asset filter — clear",
                  title: "Clear asset filter",
                  onclick: () => {
                    filters.assetId = "";
                    void load();
                  },
                },
                `Asset: ${
                  state.assets.find((asset) => asset.id === filters.assetId)?.name ??
                  filters.assetId
                }`,
                el("span", { class: "filter-chip-x", "aria-hidden": "true" }, "×"),
              )
            : null,
        ),
      ),
    );

    page.appendChild(
      el(
        "div",
        { class: "saved-views-bar card" },
        el(
          "label",
          { class: "field-inline saved-view-field" },
          el("span", { class: "field-label" }, "Saved views"),
          el(
            "select",
            {
              class: "select saved-view-select",
              "aria-label": "Saved views",
              disabled: viewsBusy || savingView,
              onchange: (event: Event) => {
                const id = (event.target as HTMLSelectElement).value;
                if (!id) {
                  savedViewId = "";
                  render();
                  return;
                }
                const view = savedViews.find((entry) => entry.id === id);
                if (view) applySavedView(view);
              },
            },
            el(
              "option",
              { value: "", selected: savedViewId === "" },
              savedViews.length > 0 ? "Choose a saved view…" : "No saved views",
            ),
            savedViews.map((view) =>
              el("option", { value: view.id, selected: view.id === savedViewId }, view.name),
            ),
          ),
        ),
        el(
          "div",
          { class: "saved-view-actions" },
          el(
            "button",
            {
              class: "btn",
              type: "button",
              disabled: savingView,
              onclick: () => {
                void saveCurrentView();
              },
            },
            savingView ? "Saving…" : "Save view",
          ),
          savedViewId
            ? el(
                "button",
                {
                  class: "btn btn-quiet",
                  type: "button",
                  disabled: viewsBusy,
                  onclick: () => {
                    void deleteSavedView();
                  },
                },
                "Delete view",
              )
            : null,
        ),
        viewsError ? el("div", { class: "saved-view-error" }, errorBox(viewsError)) : null,
      ),
    );

    const resultsActions = el(
      "div",
      { class: "results-actions" },
      hasActiveFilters()
        ? el(
            "button",
            {
              class: "btn btn-quiet",
              type: "button",
              onclick: () => {
                filters.status = "open";
                filters.typeId = "";
                filters.ownerId = "";
                filters.priority = "";
                filters.order = "due";
                filters.q = "";
                filters.teamId = "";
                filters.teamQueue = false;
                filters.assetId = "";
                filters.tag = "";
                savedViewId = "";
                void load();
              },
            },
            "Clear filters",
          )
        : null,
      canBulk && (items.length > 0 || bulkMode)
        ? el(
            "button",
            {
              class: "btn",
              type: "button",
              onclick: () => {
                bulkMode = !bulkMode;
                selectedIds.clear();
                bulkError = "";
                render();
              },
            },
            bulkMode ? "Done selecting" : "Select",
          )
        : null,
    );
    const resultsHead = el(
      "div",
      { class: "results-head" },
      el("span", { class: "result-count" }, loading ? "Loading…" : plural(total, "item")),
      resultsActions,
    );
    page.appendChild(resultsHead);

    const bulkReport = renderBulkReport();
    if (bulkReport) page.appendChild(bulkReport);

    if (error) {
      page.appendChild(el("div", { class: "card" }, errorBox(error)));
    }

    if (loading && items.length === 0) {
      page.appendChild(el("div", { class: "card loading-card" }, "Loading work items…"));
    } else if (!error && items.length === 0) {
      page.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el("p", { class: "empty-state" },
            hasActiveFilters()
              ? "No work matches these filters. Clear filters or create new work."
              : "No work items yet. Create new work to get started.",
          ),
          hasActiveFilters()
            ? el(
                "button",
                {
                  class: "btn",
                  type: "button",
                  onclick: () => {
                    filters.status = "open";
                    filters.typeId = "";
                    filters.ownerId = "";
                    filters.priority = "";
                    filters.order = "due";
                    filters.q = "";
                    filters.teamId = "";
                    filters.teamQueue = false;
                    filters.assetId = "";
                    filters.tag = "";
                    savedViewId = "";
                    void load();
                  },
                },
                "Clear filters",
              )
            : null,
          state.user?.role !== "viewer"
            ? el("a", { class: "btn btn-primary", href: "#/work/new" }, "+ New work")
            : null,
        ),
      );
    } else if (items.length > 0) {
      const today = todayStr();
      if (bulkMode && canBulk) page.appendChild(renderBulkBar());
      page.appendChild(
        el(
          "div",
          { class: "item-list" },
          items.map((item) => {
            if (!bulkMode || !canBulk) return itemCard(item, today);
            const checked = selectedIds.has(item.id);
            const editable = canBulkEdit(item);
            const failure = (bulkResults ?? []).find(
              (entry) => entry.id === item.id && !entry.ok,
            );
            return el(
              "div",
              { class: "bulk-row" },
              el(
                "label",
                {
                  class: `bulk-check-wrap${editable ? "" : " disabled"}`,
                  title: editable ? `Select ${item.title}` : "You cannot edit this item",
                },
                el("input", {
                  type: "checkbox",
                  class: "bulk-check",
                  checked,
                  disabled: !editable,
                  "aria-label": `Select ${item.title}`,
                  onchange: (event: Event) => {
                    if ((event.target as HTMLInputElement).checked) selectedIds.add(item.id);
                    else selectedIds.delete(item.id);
                    render();
                  },
                }),
              ),
              el(
                "div",
                { class: "bulk-card-col" },
                itemCard(item, today),
                failure
                  ? el(
                      "div",
                      { class: "bulk-item-error" },
                      errorBox(failure.error || "Could not update this item."),
                    )
                  : null,
              ),
            );
          }),
        ),
      );
    }

    if (moreError) page.appendChild(el("div", { class: "card" }, errorBox(moreError)));

    if (items.length > 0 && items.length < total) {
      page.appendChild(
        el(
          "div",
          { class: "load-more-row" },
          el(
            "button",
            {
              class: "btn",
              type: "button",
              disabled: loadingMore,
              onclick: () => void loadMore(),
            },
            loadingMore ? "Loading…" : `Load more (${items.length} of ${total})`,
          ),
        ),
      );
    }

    container.appendChild(page);
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    error = "";
    moreError = "";
    loadingMore = false;
    items = [];
    total = 0;
    selectedIds.clear();
    if (!keepSavedSelection) savedViewId = "";
    keepSavedSelection = false;
    syncHash();
    render();
    try {
      const [data] = await Promise.all([
        api<ItemList>(
          "GET",
          `/api/items${query({
            ...statusParams(filters.status),
            type_id: filters.typeId || undefined,
            owner_id: filters.teamQueue ? undefined : filters.ownerId || undefined,
            team_id: filters.teamId || undefined,
            queue: filters.teamQueue ? "team" : undefined,
            priority: filters.priority || undefined,
            order: filters.order,
            q: filters.q || undefined,
            tag: filters.tag || undefined,
            archived: filters.status === "archived" ? 1 : undefined,
            asset_id: filters.assetId || undefined,
            today: todayStr(),
            limit,
            offset: 0,
          })}`,
        ),
        loadTags(),
        fetchSavedViews(),
      ]);
      if (id !== requestId) return;
      items = data.items;
      total = data.total;
    } catch (err) {
      if (id !== requestId) return;
      error = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
        restorePendingListScroll();
      }
    }
  }

  async function loadMore(): Promise<void> {
    if (loadingMore) return;
    const id = requestId;
    loadingMore = true;
    moreError = "";
    render();
    try {
      const data = await api<ItemList>(
        "GET",
        `/api/items${query({
          ...statusParams(filters.status),
          type_id: filters.typeId || undefined,
          owner_id: filters.teamQueue ? undefined : filters.ownerId || undefined,
          team_id: filters.teamId || undefined,
          queue: filters.teamQueue ? "team" : undefined,
          priority: filters.priority || undefined,
          order: filters.order,
          q: filters.q || undefined,
          tag: filters.tag || undefined,
          archived: filters.status === "archived" ? 1 : undefined,
          asset_id: filters.assetId || undefined,
          today: todayStr(),
          limit,
          offset: items.length,
        })}`,
      );
      if (id !== requestId) return;
      items = [...items, ...data.items];
      total = data.total;
    } catch (err) {
      if (id !== requestId) return;
      moreError = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loadingMore = false;
        render();
      }
    }
  }

  render();
  void load();
}
