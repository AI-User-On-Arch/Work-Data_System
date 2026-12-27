import { api, ApiError, query } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { plural } from "../format.js";
import { state } from "../state.js";
import { safeHttpUrl, whenText } from "./context.js";
import type { ContextItem } from "../types.js";

const PAGE_LIMIT = 50;

interface ContextListResponse {
  items?: unknown;
  total?: unknown;
  limit?: unknown;
  offset?: unknown;
}

function contextErrorText(err: unknown): string {
  if (err instanceof ApiError && err.status === 403) {
    return "Admin access required to view imported context.";
  }
  return err instanceof Error ? err.message : String(err);
}

function deleteErrorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 403) return "Admin access required to delete context items.";
    if (err.status === 404) {
      return "This context item was not found (it may already have been deleted).";
    }
  }
  return err instanceof Error ? err.message : String(err);
}

function kindLabel(kind: string): string {
  const text = (kind || "").trim();
  if (!text) return "Context";
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function kindClass(kind: string): string {
  const normalized = (kind || "").trim().toLowerCase();
  if (normalized === "decision" || normalized === "commitment" || normalized === "update") {
    return `context-kind-${normalized}`;
  }
  return "context-kind-other";
}

export function renderAdminContext(container: HTMLElement): void {
  clear(container);
  if (state.user?.role !== "admin") {
    const page = el(
      "div",
      { class: "page admin-context-page" },
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Imported context"),
        el(
          "p",
          { class: "page-sub" },
          "Company decisions, commitments and updates imported for Ask AI.",
        ),
      ),
      el(
        "div",
        { class: "card read-only-card" },
        el("h2", null, "Admin only"),
        el("p", { class: "muted" }, "Only admins can manage imported company context."),
      ),
    );
    container.appendChild(page);
    return;
  }

  let items: ContextItem[] = [];
  let total = 0;
  let pageSize = PAGE_LIMIT;
  let searchDraft = "";
  let search = "";
  let loading = true;
  let error = "";
  let loadingMore = false;
  let moreError = "";
  let deletingId: string | null = null;
  let rowErrors: Record<string, string> = {};
  let requestId = 0;

  function parseItems(data: ContextListResponse | null): ContextItem[] {
    const raw = Array.isArray(data?.items) ? data.items : [];
    return raw.filter((entry): entry is ContextItem => {
      if (!entry || typeof entry !== "object") return false;
      const rec = entry as Record<string, unknown>;
      return typeof rec.id === "string" && typeof rec.title === "string";
    });
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    error = "";
    moreError = "";
    loadingMore = false;
    deletingId = null;
    rowErrors = {};
    items = [];
    total = 0;
    render();
    try {
      const data = await api<ContextListResponse>(
        "GET",
        `/api/context${query({
          limit: PAGE_LIMIT,
          offset: 0,
          q: search || undefined,
        })}`,
      );
      if (id !== requestId) return;
      items = parseItems(data);
      const reportedTotal =
        typeof data?.total === "number" && Number.isFinite(data.total)
          ? data.total
          : items.length;
      total = Math.max(reportedTotal, items.length);
      if (
        typeof data?.limit === "number" &&
        Number.isFinite(data.limit) &&
        data.limit > 0
      ) {
        pageSize = Math.min(Math.floor(data.limit), 200);
      }
    } catch (err) {
      if (id !== requestId) return;
      error = contextErrorText(err);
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
      const data = await api<ContextListResponse>(
        "GET",
        `/api/context${query({
          limit: pageSize,
          offset: items.length,
          q: search || undefined,
        })}`,
      );
      if (id !== requestId) return;
      const next = parseItems(data);
      const seen = new Set(items.map((entry) => entry.id));
      items = [...items, ...next.filter((entry) => !seen.has(entry.id))];
      if (typeof data?.total === "number" && Number.isFinite(data.total)) {
        total = Math.max(data.total, items.length);
      }
    } catch (err) {
      if (id !== requestId) return;
      moreError = contextErrorText(err);
    } finally {
      if (id === requestId) {
        loadingMore = false;
        render();
      }
    }
  }

  async function deleteItem(item: ContextItem): Promise<void> {
    if (deletingId) return;
    const title = item.title || item.id;
    if (!window.confirm(`Delete imported context item “${title}”? Ask AI will no longer cite it.`)) {
      return;
    }
    deletingId = item.id;
    delete rowErrors[item.id];
    rowErrors = { ...rowErrors };
    render();
    try {
      await api<unknown>(
        "DELETE",
        `/api/admin/context/${encodeURIComponent(item.id)}`,
      );
      deletingId = null;
      await load();
    } catch (err) {
      deletingId = null;
      const message = deleteErrorText(err);
      rowErrors = { ...rowErrors, [item.id]: message };
      render();
    }
  }

  function contextRow(item: ContextItem): HTMLElement {
    const title = (item.title || item.id).trim();
    const summary = (item.summary ?? "").trim();
    const kindText = (item.kind || "").trim();
    const sourceUrl = safeHttpUrl(item.source_url);
    const sourceNode = sourceUrl
      ? el(
          "a",
          {
            class: "context-source-link",
            href: sourceUrl,
            target: "_blank",
            rel: "noopener noreferrer",
          },
          "Open source",
        )
      : null;
    const decidedBy = (item.decided_by ?? "").trim();
    const decidedAt = whenText(item.decided_at);
    const metaParts: HTMLElement[] = [];
    if (decidedBy || item.decided_at) {
      const who = decidedBy || "Unknown";
      metaParts.push(
        el(
          "span",
          { class: "admin-context-meta-item" },
          `Decided by ${who}${item.decided_at ? ` · ${decidedAt}` : ""}`,
        ),
      );
    }
    metaParts.push(
      el(
        "span",
        { class: "admin-context-meta-item admin-context-source" },
        sourceNode,
        sourceNode ? el("span", { class: "muted small" }, `${item.source_product} · ${item.source_id}`) : `${item.source_product} · ${item.source_id}`,
      ),
    );
    metaParts.push(
      el(
        "span",
        { class: "admin-context-meta-item muted small" },
        `Synced ${whenText(item.synced_at)}`,
      ),
    );
    const rowError = rowErrors[item.id];
    const isDeleting = deletingId === item.id;
    const row = el(
      "article",
      { class: "card admin-context-row" },
      el(
        "div",
        { class: "admin-context-head" },
        el(
          "a",
          { class: "admin-context-title", href: `#/context/${encodeURIComponent(item.id)}` },
          title,
        ),
        kindText
          ? el(
              "span",
              { class: `badge context-kind-badge ${kindClass(kindText)}` },
              kindLabel(kindText),
            )
          : null,
        el("span", { class: "muted small admin-context-id mono" }, item.id),
      ),
      summary
        ? el("p", { class: "admin-context-summary", title: summary }, summary)
        : el("p", { class: "admin-context-summary muted" }, "No summary recorded."),
      el("div", { class: "admin-context-meta" }, metaParts),
      rowError
        ? el(
            "p",
            { class: "inline-message inline-error admin-context-row-error", role: "alert" },
            rowError,
          )
        : null,
      el(
        "div",
        { class: "admin-context-actions" },
        el("a", { class: "btn btn-quiet", href: `#/context/${encodeURIComponent(item.id)}` }, "View"),
        el(
          "button",
          {
            class: "btn btn-danger admin-context-delete",
            type: "button",
            disabled: deletingId !== null,
            onclick: () => {
              void deleteItem(item);
            },
          },
          isDeleting ? "Deleting…" : "Delete",
        ),
      ),
    );
    return row;
  }

  function render(): void {
    clear(container);
    const pageEl = el("div", { class: "page admin-context-page" });
    pageEl.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Imported context"),
        el(
          "p",
          { class: "page-sub" },
          "Company decisions, commitments and updates imported for Ask AI. Read-only except deleting stale rows.",
        ),
      ),
    );

    const searchInput = el("input", {
      class: "input admin-context-search-input",
      id: "context-search",
      type: "search",
      placeholder: "Search title, summary, decided by or source id",
      "aria-label": "Search imported context",
      value: searchDraft,
      oninput: (event: Event) => {
        searchDraft = (event.target as HTMLInputElement).value;
      },
    });
    const hasSearch = search !== "";
    pageEl.appendChild(
      el(
        "form",
        {
          class: "card admin-context-search",
          onsubmit: (event: Event) => {
            event.preventDefault();
            search = searchDraft.trim();
            void load();
          },
        },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "context-search" }, "Search"),
          searchInput,
        ),
        el(
          "div",
          { class: "admin-context-search-actions" },
          el("button", { class: "btn btn-primary", type: "submit" }, "Search"),
          hasSearch
            ? el(
                "button",
                {
                  class: "btn btn-quiet",
                  type: "button",
                  onclick: () => {
                    searchDraft = "";
                    search = "";
                    void load();
                  },
                },
                "Clear",
              )
            : null,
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
          loading
            ? "Loading…"
            : `${plural(total, "context item")}${hasSearch ? " match the search" : ""}`,
        ),
        el(
          "button",
          {
            class: "btn btn-quiet",
            type: "button",
            disabled: loading,
            onclick: () => {
              void load();
            },
          },
          loading ? "Refreshing…" : "Refresh",
        ),
      ),
    );

    if (error) {
      pageEl.appendChild(
        el(
          "div",
          { class: "card admin-context-error-card" },
          errorBox(error),
          el(
            "div",
            { class: "form-actions" },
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
        el("div", { class: "card loading-card" }, "Loading imported context…"),
      );
    } else if (items.length === 0) {
      pageEl.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el(
            "p",
            { class: "empty-state" },
            hasSearch
              ? "No context items match this search."
              : "No imported context items yet.",
          ),
          hasSearch
            ? el(
                "button",
                {
                  class: "btn",
                  type: "button",
                  onclick: () => {
                    searchDraft = "";
                    search = "";
                    void load();
                  },
                },
                "Clear search",
              )
            : el(
                "p",
                { class: "muted small" },
                "Import a work-data.context file with make import-context FILE=….",
              ),
        ),
      );
    } else {
      pageEl.appendChild(
        el(
          "section",
          { class: "admin-context-list", "aria-label": "Imported context items" },
          items.map(contextRow),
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
              disabled: loadingMore || deletingId !== null,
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
