import { api, ApiError, query } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { formatDateTime, plural } from "../format.js";
import { state } from "../state.js";
import type { AuditEntry, AuditList } from "../types.js";

const PAGE_LIMIT = 50;

const KIND_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "All kinds" },
  { value: "auth", label: "Sign-ins" },
  { value: "user", label: "Users" },
  { value: "team", label: "Teams" },
  { value: "config", label: "Config" },
  { value: "export", label: "Export" },
];

const KNOWN_ACTIONS: Record<string, string> = {
  login: "Signed in",
  sign_in: "Signed in",
  signed_in: "Signed in",
  login_failed: "Failed sign-in",
  failed_login: "Failed sign-in",
  logout: "Signed out",
  sign_out: "Signed out",
  signed_out: "Signed out",
  password_reset: "Password reset",
  password_changed: "Password changed",
  user_created: "User created",
  user_updated: "User updated",
  user_created_password_reset: "User password reset",
  user_activated: "User activated",
  user_deactivated: "User deactivated",
  role_changed: "Role changed",
  team_created: "Team created",
  team_updated: "Team updated",
  config_updated: "Config updated",
  export_created: "Export created",
};

function readableAction(action: string): string {
  const key = (action ?? "").trim();
  if (!key) return "Unknown action";
  const known = KNOWN_ACTIONS[key.toLowerCase()];
  if (known) return known;
  const spaced = key
    .toLowerCase()
    .replace(/[._-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return spaced ? spaced.charAt(0).toUpperCase() + spaced.slice(1) : key;
}

function detailsText(details: AuditEntry["details"]): string {
  if (details === null || details === undefined) return "";
  if (typeof details === "string") {
    const trimmed = details.trim();
    if (!trimmed) return "";
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (parsed && typeof parsed === "object") {
        return JSON.stringify(parsed, null, 2);
      }
    } catch {
      // Plain text detail; show as-is.
    }
    return trimmed;
  }
  if (typeof details === "object") {
    if (Object.keys(details as Record<string, unknown>).length === 0) return "";
    try {
      return JSON.stringify(details, null, 2);
    } catch {
      return String(details);
    }
  }
  return String(details);
}

function auditErrorText(err: unknown): string {
  if (err instanceof ApiError && err.status === 403) {
    return "Admin access required to view the audit log.";
  }
  return err instanceof Error ? err.message : String(err);
}

export function renderAudit(container: HTMLElement): void {
  clear(container);
  const page = el("div", { class: "page audit-page" });

  page.appendChild(
    el(
      "header",
      { class: "page-header" },
      el("h1", null, "Audit log"),
      el("p", { class: "page-sub" }, "Administrative changes and sign-ins."),
    ),
  );

  if (state.user?.role !== "admin") {
    page.appendChild(
      el(
        "div",
        { class: "card read-only-card" },
        el("h2", null, "Admin only"),
        el("p", { class: "muted" }, "Only admins can view the audit log."),
      ),
    );
    container.appendChild(page);
    return;
  }

  let items: AuditEntry[] = [];
  let total = 0;
  let loading = true;
  let error = "";
  let loadingMore = false;
  let moreError = "";
  let requestId = 0;
  let kind = "";
  let entityId = "";

  function hasActiveFilters(): boolean {
    return kind !== "" || entityId.trim() !== "";
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    error = "";
    moreError = "";
    loadingMore = false;
    items = [];
    total = 0;
    render();
    try {
      const data = await api<AuditList>(
        "GET",
        `/api/admin/audit${query({
          limit: PAGE_LIMIT,
          offset: 0,
          kind: kind || undefined,
          entity_id: entityId.trim() || undefined,
        })}`,
      );
      if (id !== requestId) return;
      items = Array.isArray(data?.items) ? data.items : [];
      total =
        typeof data?.total === "number" && Number.isFinite(data.total)
          ? data.total
          : items.length;
    } catch (err) {
      if (id !== requestId) return;
      error = auditErrorText(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
      }
    }
  }

  async function loadMore(): Promise<void> {
    if (loadingMore || loading) return;
    const id = requestId;
    loadingMore = true;
    moreError = "";
    render();
    try {
      const data = await api<AuditList>(
        "GET",
        `/api/admin/audit${query({
          limit: PAGE_LIMIT,
          offset: items.length,
          kind: kind || undefined,
          entity_id: entityId.trim() || undefined,
        })}`,
      );
      if (id !== requestId) return;
      const next = Array.isArray(data?.items) ? data.items : [];
      items = [...items, ...next];
      if (typeof data?.total === "number" && Number.isFinite(data.total)) {
        total = data.total;
      }
    } catch (err) {
      if (id !== requestId) return;
      moreError = auditErrorText(err);
    } finally {
      if (id === requestId) {
        loadingMore = false;
        render();
      }
    }
  }

  function auditRow(entry: AuditEntry): HTMLElement {
    const row = el(
      "article",
      { class: "audit-row" },
      el(
        "div",
        { class: "audit-row-head" },
        el("span", { class: "audit-action" }, readableAction(entry.action)),
        el(
          "span",
          { class: "audit-actor muted small" },
          `by ${entry.actor_label || "System"}`,
        ),
        el(
          "time",
          {
            class: "audit-time muted small",
            dateTime: entry.at || undefined,
          },
          formatDateTime(entry.at),
        ),
      ),
    );

    const kindText = entry.entity_kind || "";
    const entityText = entry.entity_id || "";
    if (kindText || entityText) {
      row.appendChild(
        el(
          "div",
          { class: "audit-meta" },
          kindText
            ? el("span", { class: "badge audit-entity-kind" }, kindText)
            : null,
          entityText
            ? el("span", { class: "audit-entity-id mono small" }, entityText)
            : null,
        ),
      );
    }

    const pretty = detailsText(entry.details);
    if (pretty) {
      row.appendChild(
        el(
          "details",
          { class: "audit-details" },
          el("summary", { class: "audit-details-summary" }, "Details"),
          el("pre", { class: "audit-json mono" }, pretty),
        ),
      );
    }
    return row;
  }

  function render(): void {
    clear(container);
    const pageEl = el("div", { class: "page audit-page" });
    pageEl.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Audit log"),
        el("p", { class: "page-sub" }, "Administrative changes and sign-ins."),
      ),
    );

    const kindSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Filter by kind",
        onchange: (event: Event) => {
          kind = (event.target as HTMLSelectElement).value;
          void load();
        },
      },
      KIND_OPTIONS.map((option) =>
        el(
          "option",
          { value: option.value, selected: option.value === kind },
          option.label,
        ),
      ),
    );
    const entityInput = el("input", {
      class: "input",
      type: "text",
      placeholder: "e.g. usr_… or wrk_…",
      "aria-label": "Filter by entity id",
      value: entityId,
      oninput: (event: Event) => {
        entityId = (event.target as HTMLInputElement).value;
      },
    });
    pageEl.appendChild(
      el(
        "form",
        {
          class: "card audit-filters",
          onsubmit: (event: Event) => {
            event.preventDefault();
            void load();
          },
        },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Kind"),
          kindSelect,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label" }, "Entity id"),
          entityInput,
        ),
        el(
          "div",
          { class: "audit-filter-actions" },
          el("button", { class: "btn", type: "submit" }, "Apply"),
        ),
      ),
    );

    pageEl.appendChild(
      el(
        "div",
        { class: "results-head" },
        el(
          "span",
          { class: "result-count" },
          loading ? "Loading…" : plural(total, "entry", "entries"),
        ),
        hasActiveFilters()
          ? el(
              "button",
              {
                class: "btn btn-quiet",
                type: "button",
                onclick: () => {
                  kind = "";
                  entityId = "";
                  void load();
                },
              },
              "Clear filters",
            )
          : null,
      ),
    );

    if (error) {
      pageEl.appendChild(
        el(
          "div",
          { class: "card audit-error-card" },
          errorBox(error),
          el(
            "div",
            { class: "audit-error-actions" },
            el(
              "button",
              {
                class: "btn",
                type: "button",
                onclick: () => {
                  void load();
                },
              },
              "Retry",
            ),
          ),
        ),
      );
      container.appendChild(pageEl);
      return;
    }

    if (loading && items.length === 0) {
      pageEl.appendChild(
        el("div", { class: "card loading-card" }, "Loading audit log…"),
      );
    } else if (items.length === 0) {
      pageEl.appendChild(
        el(
          "div",
          { class: "card empty-card audit-empty" },
          el(
            "p",
            { class: "empty-state" },
            hasActiveFilters()
              ? "No audit entries match these filters."
              : "No audit entries yet.",
          ),
          hasActiveFilters()
            ? el(
                "button",
                {
                  class: "btn",
                  type: "button",
                  onclick: () => {
                    kind = "";
                    entityId = "";
                    void load();
                  },
                },
                "Clear filters",
              )
            : null,
        ),
      );
    } else {
      pageEl.appendChild(
        el(
          "section",
          { class: "card audit-card", "aria-label": "Audit entries" },
          el("div", { class: "audit-list" }, items.map(auditRow)),
        ),
      );
    }

    if (moreError) {
      pageEl.appendChild(el("div", { class: "card" }, errorBox(moreError)));
    }

    if (items.length > 0 && items.length < total) {
      pageEl.appendChild(
        el(
          "div",
          { class: "load-more-row" },
          el(
            "button",
            {
              class: "btn",
              type: "button",
              disabled: loadingMore,
              onclick: () => {
                void loadMore();
              },
            },
            loadingMore
              ? "Loading…"
              : `Load more (${items.length} of ${total})`,
          ),
        ),
      );
    }

    container.appendChild(pageEl);
  }

  render();
  void load();
}
