import { api, ApiError, notifyUnauthorized } from "../api.js";
import { clear, el, errorBox, replaceChildren } from "../dom.js";
import { todayStr } from "../format.js";
import { refreshTypes, state } from "../state.js";

interface ImportResponse {
  ok?: boolean;
  counts?: Record<string, unknown>;
  conflicts?: unknown;
  errors?: unknown;
  warnings?: unknown;
  created?: unknown;
  skipped?: unknown;
  types_create?: unknown;
  types_existing?: unknown;
  rules_create?: unknown;
  rules_existing?: unknown;
  types_created?: unknown;
  rules_created?: unknown;
  [key: string]: unknown;
}

interface CountItem {
  label: string;
  value: string;
}

const PREVIEW_COUNT_LABELS: Record<string, string> = {
  types_create: "Work types to create",
  types_existing: "Work types already present (skip)",
  rules_create: "Recurrence rules to create",
  rules_existing: "Recurrence rules already present (skip)",
  created: "Created",
  skipped: "Skipped",
  updated: "Updated",
  total: "Total",
};

const APPLY_COUNT_LABELS: Record<string, string> = {
  types_create: "Work types created",
  types_existing: "Work types skipped (identical)",
  rules_create: "Recurrence rules created",
  rules_existing: "Recurrence rules skipped (identical)",
  created: "Created",
  skipped: "Skipped",
  updated: "Updated",
  total: "Total",
};

const CONFLICT_KIND_LABELS: Record<string, string> = {
  work_type: "Work type",
  recurrence_rule: "Recurrence rule",
};

function humanizeKey(key: string): string {
  const spaced = key.replace(/[_-]+/g, " ").trim();
  if (!spaced) return key;
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

function collectCounts(res: ImportResponse, applied: boolean): CountItem[] {
  const labels = applied ? APPLY_COUNT_LABELS : PREVIEW_COUNT_LABELS;
  const out: CountItem[] = [];
  const seenLabels = new Set<string>();
  const push = (key: string, value: number): void => {
    const label = labels[key] ?? humanizeKey(key);
    if (seenLabels.has(label)) return;
    seenLabels.add(label);
    out.push({ label, value: String(value) });
  };
  const pushObject = (obj: unknown): void => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return;
    for (const [key, value] of Object.entries(obj as Record<string, unknown>)) {
      if (typeof value === "number" && Number.isFinite(value)) {
        push(key, value);
      } else if (value && typeof value === "object" && !Array.isArray(value)) {
        for (const [innerKey, innerValue] of Object.entries(value as Record<string, unknown>)) {
          if (typeof innerValue === "number" && Number.isFinite(innerValue)) {
            push(innerKey, innerValue);
          }
        }
      }
    }
  };
  if (res.counts && typeof res.counts === "object" && !Array.isArray(res.counts)) {
    pushObject(res.counts);
  }
  if (out.length === 0) {
    const direct: Record<string, unknown> = {};
    for (const key of [
      "types_create",
      "types_existing",
      "rules_create",
      "rules_existing",
      "types_created",
      "rules_created",
      "created",
      "skipped",
      "updated",
      "total",
    ]) {
      if (key in res) direct[key] = res[key];
    }
    pushObject(direct);
  }
  return out;
}

function conflictText(item: unknown): string {
  if (typeof item === "string") return item;
  if (item && typeof item === "object") {
    const rec = item as Record<string, unknown>;
    const kind = typeof rec.kind === "string" ? rec.kind.trim() : "";
    const name = rec.name ?? rec.title ?? rec.type_name ?? rec.rule ?? rec.id;
    const reason = rec.reason ?? rec.message ?? rec.detail ?? rec.error ?? rec.conflict;
    const parts: string[] = [];
    if (kind) parts.push(CONFLICT_KIND_LABELS[kind] ?? humanizeKey(kind));
    if (name !== undefined && name !== null && name !== "") parts.push(String(name));
    if (reason !== undefined && reason !== null && reason !== "" && reason !== name) {
      parts.push(String(reason));
    }
    if (parts.length > 0) return parts.join(" — ");
    try {
      return JSON.stringify(item);
    } catch {
      return String(item);
    }
  }
  return String(item);
}

function extractConflicts(res: ImportResponse): string[] {
  const raw = res.conflicts ?? res.errors ?? res.warnings;
  if (Array.isArray(raw)) return raw.map(conflictText);
  if (typeof raw === "string" && raw.trim()) return [raw.trim()];
  return [];
}

function importErrorText(err: unknown): string {
  if (err instanceof ApiError && err.status === 403) {
    return "Admin access required to import config.";
  }
  return err instanceof Error ? err.message : String(err);
}

function exportErrorText(response: Response, raw: string): string {
  if (response.status === 403) return "Admin access required to export config.";
  if (raw) {
    try {
      const parsed: unknown = JSON.parse(raw);
      if (parsed && typeof parsed === "object" && "detail" in parsed) {
        const detail = (parsed as Record<string, unknown>).detail;
        if (typeof detail === "string") return detail;
        if (detail !== undefined) return JSON.stringify(detail);
      }
    } catch {
      return raw.slice(0, 300);
    }
  }
  return `${response.status} ${response.statusText}`;
}

export function renderConfig(container: HTMLElement): void {
  if (state.user?.role !== "admin") {
    clear(container);
    const page = el(
      "div",
      { class: "page config-page" },
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Config export/import"),
        el(
          "p",
          { class: "page-sub" },
          "Export or import company setup as a work-data.config JSON file.",
        ),
      ),
      el(
        "div",
        { class: "card read-only-card" },
        el("h2", null, "Admin only"),
        el("p", { class: "muted" }, "Only admins can export or import configuration."),
      ),
    );
    container.appendChild(page);
    return;
  }

  let exporting = false;
  let exportError = "";
  let configText = "";
  let fileName = "";
  let importError = "";
  let previewBusy = false;
  let applyBusy = false;
  let preview: ImportResponse | null = null;
  let previewCounts: CountItem[] = [];
  let previewConflicts: string[] = [];
  let previewOk = false;
  let previewFingerprint = "";
  let applyResult: ImportResponse | null = null;
  let applyCounts: CountItem[] = [];
  let applyConflicts: string[] = [];
  let applyOk = false;

  let errorHostEl: HTMLElement | null = null;
  let previewHostEl: HTMLElement | null = null;
  let resultHostEl: HTMLElement | null = null;
  let applyButtonEl: HTMLButtonElement | null = null;
  let applyHintEl: HTMLElement | null = null;

  function canApplyNow(): boolean {
    return (
      !previewBusy &&
      !applyBusy &&
      preview !== null &&
      previewOk &&
      previewConflicts.length === 0 &&
      previewFingerprint !== "" &&
      previewFingerprint === configText.trim()
    );
  }

  function applyHintText(): string {
    if (applyBusy) return "Applying import…";
    if (previewBusy) return "Checking config…";
    if (applyOk) return "Import applied.";
    if (preview && previewConflicts.length > 0) {
      return "Resolve the conflicts listed above before applying.";
    }
    if (preview && !previewOk) {
      return "Preview reported problems that block the import — fix the config and preview again.";
    }
    if (preview && previewFingerprint !== configText.trim()) {
      return "Config changed — run Preview import again.";
    }
    if (preview) {
      return "Preview passed. Apply creates missing entries; identical existing entries are skipped.";
    }
    return "Run Preview import to check the file before applying. Apply is disabled until the preview has no conflicts.";
  }

  function updateApplyState(): void {
    if (applyButtonEl) {
      applyButtonEl.disabled = previewBusy || applyBusy || !canApplyNow();
    }
    if (applyHintEl) applyHintEl.textContent = applyHintText();
  }

  function renderErrorHost(): void {
    if (!errorHostEl) return;
    replaceChildren(errorHostEl);
    if (importError) errorHostEl.appendChild(errorBox(importError));
  }

  function countsGrid(counts: CountItem[]): HTMLElement | null {
    if (counts.length === 0) return null;
    return el(
      "div",
      { class: "config-count-grid" },
      counts.map((entry) =>
        el(
          "div",
          { class: "config-count" },
          el("strong", null, entry.value),
          el("span", null, entry.label),
        ),
      ),
    );
  }

  function renderPreviewHost(): void {
    if (!previewHostEl) return;
    replaceChildren(previewHostEl);
    if (previewBusy) {
      previewHostEl.appendChild(
        el("p", { class: "muted small" }, "Running preview (dry run)…"),
      );
      return;
    }
    if (!preview) return;
    const block = el("div", { class: "config-preview" });
    block.appendChild(el("h3", { class: "config-subhead" }, "Preview (dry run)"));
    if (previewConflicts.length > 0) {
      block.appendChild(
        el(
          "p",
          { class: "inline-message inline-warn" },
          `${previewConflicts.length} conflict${previewConflicts.length === 1 ? "" : "s"} found. Apply is disabled until these are resolved.`,
        ),
      );
    } else if (previewOk) {
      block.appendChild(
        el("p", { class: "inline-message inline-ok" }, "Config is valid — no conflicts."),
      );
    } else {
      block.appendChild(
        el(
          "p",
          { class: "inline-message inline-warn" },
          "Preview reported problems that block the import.",
        ),
      );
    }
    const grid = countsGrid(previewCounts);
    if (grid) block.appendChild(grid);
    if (previewConflicts.length > 0) {
      block.appendChild(
        el(
          "ul",
          { class: "config-conflict-list" },
          previewConflicts.map((text) => el("li", null, text)),
        ),
      );
    }
    previewHostEl.appendChild(block);
  }

  function renderResultHost(): void {
    if (!resultHostEl) return;
    replaceChildren(resultHostEl);
    if (applyBusy) {
      resultHostEl.appendChild(
        el("p", { class: "muted small" }, "Applying import…"),
      );
      return;
    }
    if (!applyResult) return;
    const block = el("div", { class: "config-result" });
    block.appendChild(el("h3", { class: "config-subhead" }, "Import result"));
    block.appendChild(
      applyOk
        ? el("p", { class: "inline-message inline-ok" }, "Import applied.")
        : el(
            "p",
            { class: "inline-message inline-warn" },
            "Import finished with issues. Review the details below.",
          ),
    );
    const grid = countsGrid(applyCounts);
    if (grid) block.appendChild(grid);
    if (applyConflicts.length > 0) {
      block.appendChild(
        el(
          "ul",
          { class: "config-conflict-list" },
          applyConflicts.map((text) => el("li", null, text)),
        ),
      );
    }
    resultHostEl.appendChild(block);
  }

  async function exportConfig(): Promise<void> {
    if (exporting) return;
    exporting = true;
    exportError = "";
    render();
    try {
      const response = await fetch("/api/admin/config-export", {
        credentials: "same-origin",
      });
      if (!response.ok) {
        const raw = await response.text().catch(() => "");
        if (response.status === 401) {
          exporting = false;
          notifyUnauthorized();
          return;
        }
        throw new Error(exportErrorText(response, raw));
      }
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") ?? "";
      let filename = `work-data-${todayStr()}.config.json`;
      const match = /filename\*?=(?:UTF-8''|")?([^";]+)/i.exec(disposition);
      if (match && match[1]) {
        try {
          filename = decodeURIComponent(match[1].replace(/^"|"$/g, ""));
        } catch {
          filename = match[1];
        }
      }
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      link.rel = "noopener";
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      exportError = err instanceof Error ? err.message : String(err);
    } finally {
      exporting = false;
      render();
    }
  }

  function parseConfigInput():
    | { ok: true; config: unknown; fingerprint: string }
    | { ok: false; message: string } {
    const text = configText.trim();
    if (!text) return { ok: false, message: "Choose a JSON file or paste a config first." };
    let parsed: unknown;
    try {
      parsed = JSON.parse(text);
    } catch (err) {
      return {
        ok: false,
        message: `Invalid JSON: ${err instanceof Error ? err.message : String(err)}`,
      };
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ok: false, message: "Config must be a JSON object." };
    }
    return { ok: true, config: parsed, fingerprint: text };
  }

  function clearResults(): void {
    preview = null;
    previewCounts = [];
    previewConflicts = [];
    previewOk = false;
    previewFingerprint = "";
    applyResult = null;
    applyCounts = [];
    applyConflicts = [];
    applyOk = false;
    importError = "";
  }

  async function previewImport(): Promise<void> {
    if (previewBusy || applyBusy) return;
    const parsed = parseConfigInput();
    applyResult = null;
    applyCounts = [];
    applyConflicts = [];
    applyOk = false;
    if (!parsed.ok) {
      preview = null;
      previewCounts = [];
      previewConflicts = [];
      previewOk = false;
      previewFingerprint = "";
      importError = parsed.message;
      render();
      return;
    }
    previewBusy = true;
    importError = "";
    render();
    try {
      const res = await api<ImportResponse>("POST", "/api/admin/config-import", {
        dry_run: true,
        config: parsed.config,
      });
      preview = res && typeof res === "object" ? res : {};
      previewCounts = collectCounts(preview, false);
      previewConflicts = extractConflicts(preview);
      previewOk = preview.ok !== false;
      previewFingerprint = parsed.fingerprint;
    } catch (err) {
      preview = null;
      previewCounts = [];
      previewConflicts = [];
      previewOk = false;
      previewFingerprint = "";
      importError = importErrorText(err);
    } finally {
      previewBusy = false;
      render();
    }
  }

  async function applyImport(): Promise<void> {
    if (previewBusy || applyBusy) return;
    if (!canApplyNow()) {
      importError = "Run Preview import first and resolve any conflicts.";
      render();
      return;
    }
    const parsed = parseConfigInput();
    if (!parsed.ok) {
      importError = parsed.message;
      render();
      return;
    }
    if (
      !window.confirm(
        "Apply this config import? Missing work types and recurrence rules will be created; identical existing entries are skipped.",
      )
    ) {
      return;
    }
    applyBusy = true;
    importError = "";
    applyResult = null;
    applyCounts = [];
    applyConflicts = [];
    applyOk = false;
    render();
    try {
      const res = await api<ImportResponse>("POST", "/api/admin/config-import", {
        dry_run: false,
        config: parsed.config,
      });
      applyResult = res && typeof res === "object" ? res : {};
      applyCounts = collectCounts(applyResult, true);
      applyConflicts = extractConflicts(applyResult);
      applyOk = applyResult.ok !== false && applyConflicts.length === 0;
      if (applyOk) {
        preview = null;
        previewCounts = [];
        previewConflicts = [];
        previewOk = false;
        previewFingerprint = "";
        void refreshTypes().catch(() => undefined);
      }
    } catch (err) {
      applyResult = null;
      if (err instanceof ApiError && err.status === 409) {
        // Conflicts appeared since the preview; the preview is now stale.
        preview = null;
        previewCounts = [];
        previewConflicts = [];
        previewOk = false;
        previewFingerprint = "";
        importError = `${importErrorText(err)} Run Preview import again before applying.`;
      } else {
        importError = importErrorText(err);
      }
    } finally {
      applyBusy = false;
      render();
    }
  }

  function render(): void {
    clear(container);
    const page = el("div", { class: "page config-page" });
    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Config export/import"),
        el(
          "p",
          { class: "page-sub" },
          "Export company setup or import a work-data.config JSON file. No people, users or secrets are included.",
        ),
      ),
    );

    page.appendChild(
      el(
        "section",
        { class: "card config-export-card" },
        el("h2", null, "Export config"),
        el(
          "p",
          { class: "muted small" },
          "Download work types, checklists and recurrence rules as a work-data.config JSON file.",
        ),
        exportError ? errorBox(exportError) : null,
        el(
          "div",
          { class: "form-actions" },
          el(
            "button",
            {
              class: "btn btn-primary config-export-btn",
              type: "button",
              disabled: exporting,
              onclick: () => {
                void exportConfig();
              },
            },
            exporting ? "Preparing…" : "Export config",
          ),
        ),
      ),
    );

    const fileInput = el("input", {
      class: "input config-file-input",
      id: "config-file",
      type: "file",
      accept: ".json,application/json",
      disabled: previewBusy || applyBusy,
      onchange: (event: Event) => {
        const file = (event.target as HTMLInputElement).files?.[0];
        if (!file) return;
        file
          .text()
          .then((text) => {
            configText = text;
            fileName = file.name;
            clearResults();
            render();
          })
          .catch((err: unknown) => {
            importError = `Could not read file: ${err instanceof Error ? err.message : String(err)}`;
            render();
          });
      },
    });
    const jsonInput = el("textarea", {
      class: "textarea config-json",
      id: "config-json",
      rows: 10,
      spellcheck: false,
      placeholder: '{"schema":"work-data.config","version":1,...}',
      value: configText,
      disabled: previewBusy || applyBusy,
      oninput: (event: Event) => {
        configText = (event.target as HTMLTextAreaElement).value;
        const hadResults =
          preview !== null ||
          applyResult !== null ||
          importError !== "" ||
          applyOk;
        clearResults();
        if (hadResults) {
          renderErrorHost();
          renderPreviewHost();
          renderResultHost();
        }
        updateApplyState();
      },
    });
    errorHostEl = el("div", { class: "config-error-host" });
    previewHostEl = el("div", { class: "config-preview-host", "aria-live": "polite" });
    resultHostEl = el("div", { class: "config-result-host", "aria-live": "polite" });
    applyButtonEl = el(
      "button",
      {
        class: "btn btn-primary config-apply-btn",
        type: "button",
        disabled: true,
        onclick: () => {
          void applyImport();
        },
      },
      "Apply import",
    );
    applyHintEl = el("p", { class: "muted small config-apply-hint" });

    page.appendChild(
      el(
        "form",
        {
          class: "card form-card config-import-card",
          onsubmit: (event: Event) => {
            event.preventDefault();
            void previewImport();
          },
        },
        el("h2", null, "Import config"),
        el(
          "p",
          { class: "muted small" },
          "Choose a JSON file or paste a work-data.config document. Preview checks it without writing; Apply creates missing entries only.",
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "config-file" }, "JSON file"),
          fileInput,
          fileName
            ? el("p", { class: "muted small config-file-name" }, `Loaded file: ${fileName}`)
            : null,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "config-json" }, "Or paste JSON"),
          jsonInput,
        ),
        errorHostEl,
        el(
          "div",
          { class: "form-actions config-import-actions" },
          el(
            "button",
            {
              class: "btn",
              type: "submit",
              disabled: previewBusy || applyBusy,
            },
            previewBusy ? "Checking…" : "Preview import",
          ),
          applyButtonEl,
        ),
        applyHintEl,
        previewHostEl,
        resultHostEl,
      ),
    );
    container.appendChild(page);
    renderErrorHost();
    renderPreviewHost();
    renderResultHost();
    updateApplyState();
  }

  render();
}
