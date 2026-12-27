import { api, ApiError } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { formatDate, formatDateTime } from "../format.js";
import type { ContextItem } from "../types.js";

export function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const text = raw.trim();
  if (!text) return null;
  try {
    const url = new URL(text);
    if (url.protocol === "http:" || url.protocol === "https:") return text;
  } catch {
    // Not an absolute URL.
  }
  return null;
}

export function whenText(value: string | null | undefined): string {
  if (!value) return "—";
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? formatDate(value) : formatDateTime(value);
}

function detailRow(label: string, value: string | HTMLElement | null): HTMLElement {
  return el(
    "div",
    { class: "context-row" },
    el("span", { class: "field-label" }, label),
    el("div", { class: "context-value" }, value ?? "—"),
  );
}

export function renderContext(container: HTMLElement, contextId: string): void {
  let item: ContextItem | null = null;
  let loading = true;
  let error = "";
  let notFound = false;
  let requestId = 0;

  function render(): void {
    clear(container);
    const page = el("div", { class: "page context-page" });
    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("a", { class: "back-link", href: "#/ask" }, "← Ask"),
        el("h1", null, notFound ? "Context item not found" : item?.title ?? "Context"),
        el("p", { class: "page-sub" }, "Read-only imported company context."),
      ),
    );

    if (loading && !item) {
      page.appendChild(el("div", { class: "card loading-card" }, "Loading context…"));
      container.appendChild(page);
      return;
    }
    if (notFound) {
      page.appendChild(
        el(
          "div",
          { class: "card not-found" },
          el(
            "p",
            { class: "muted" },
            "No context item with id ",
            el("span", { class: "mono" }, contextId),
            " exists.",
          ),
          el("a", { class: "btn btn-primary", href: "#/ask" }, "Back to Ask"),
        ),
      );
      container.appendChild(page);
      return;
    }
    if (error && !item) {
      page.appendChild(el("div", { class: "card" }, errorBox(error)));
      container.appendChild(page);
      return;
    }
    if (!item) return;

    const sourceUrl = safeHttpUrl(item.source_url);
    const sourceLine = sourceUrl
      ? el(
          "a",
          { class: "context-source-link", href: sourceUrl, target: "_blank", rel: "noopener noreferrer" },
          "Open source",
        )
      : el("span", { class: "muted" }, `${item.source_product} · ${item.source_id}`);
    const card = el(
      "section",
      { class: "card context-card" },
      el("div", { class: "card-head" }, el("h2", null, item.title)),
      error ? errorBox(error) : null,
      el(
        "div",
        { class: "context-summary" },
        el("div", { class: "field-label" }, "Summary"),
        el("p", null, item.summary?.trim() ? item.summary : "No summary recorded."),
      ),
      el(
        "div",
        { class: "context-grid" },
        detailRow("Kind", el("span", { class: "badge type-badge" }, item.kind)),
        detailRow("Decided by", item.decided_by || "—"),
        detailRow("Decided at", whenText(item.decided_at)),
        detailRow("Source", el("div", { class: "context-source" }, sourceLine,
          el("span", { class: "muted small" }, ` ${item.source_product} · ${item.source_id}`))),
        detailRow("Source updated", whenText(item.source_updated_at)),
        detailRow("Synced", whenText(item.synced_at)),
      ),
    );
    page.appendChild(card);
    container.appendChild(page);
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    error = "";
    notFound = false;
    render();
    try {
      const data = await api<ContextItem>(
        "GET",
        `/api/context/${encodeURIComponent(contextId)}`,
      );
      if (id !== requestId) return;
      item = data;
    } catch (err) {
      if (id !== requestId) return;
      item = null;
      if (err instanceof ApiError && err.status === 404) notFound = true;
      else error = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
      }
    }
  }

  render();
  void load();
}
