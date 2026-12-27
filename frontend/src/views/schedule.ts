import { api, query } from "../api.js";
import { typeBadge } from "../card.js";
import { clear, el, errorBox, replaceChildren } from "../dom.js";
import { formatDate, todayStr } from "../format.js";
import { state } from "../state.js";
import type { RecurrenceRule, RunResult } from "../types.js";

export function renderSchedule(container: HTMLElement): void {
  let rules: RecurrenceRule[] = [];
  let loading = true;
  let loadError = "";
  let running = false;
  let runResult: RunResult | null = null;
  let runError = "";
  let togglingId: string | null = null;
  const toggleErrors: Record<string, string> = {};
  let creating = false;
  let formError = "";
  let formNotice = "";
  let requestId = 0;

  const drafts = {
    title: "",
    typeId: "",
    subject: "",
    ownerId: "",
    interval: "",
    nextDue: "",
    details: "",
  };

  function renderRulesSection(): HTMLElement {
    const section = el(
      "section",
      { class: "rules-section" },
      el("h2", { class: "section-title" }, "Rules"),
    );
    if (loading && rules.length === 0) {
      section.appendChild(el("div", { class: "card loading-card" }, "Loading rules…"));
      return section;
    }
    if (loadError) section.appendChild(el("div", { class: "card" }, errorBox(loadError)));
    if (rules.length === 0 && !loadError) {
      section.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el(
            "p",
            { class: "empty-state" },
            state.user?.role === "admin" || state.user?.role === "manager"
              ? "No recurring rules yet. Create one below."
              : "No recurring rules yet.",
          ),
        ),
      );
      return section;
    }
    const today = todayStr();
    section.appendChild(
      el(
        "div",
        { class: "rule-list" },
        rules.map((rule) => {
          const dueNow = rule.next_due_on <= today;
          const busy = togglingId !== null;
          const card = el(
            "article",
            { class: `card rule-card${rule.active ? "" : " rule-paused"}` },
            el(
              "div",
              { class: "rule-head" },
              el("h3", { class: "rule-title" }, rule.title),
              el(
                "div",
                { class: "rule-badges" },
                typeBadge(rule.type_name),
                rule.active
                  ? el("span", { class: "badge active-badge" }, "Active")
                  : el("span", { class: "badge paused-badge" }, "Paused"),
              ),
            ),
            el(
              "div",
              { class: "rule-meta" },
              rule.subject ? el("span", null, rule.subject) : null,
              el("span", null, rule.owner_name ?? "Unassigned"),
              el("span", null, `Every ${rule.interval_days} days`),
              el(
                "span",
                {
                  class: dueNow ? "rule-due due-now" : "rule-due",
                  title: `Next due date: ${formatDate(rule.next_due_on)}`,
                },
                dueNow
                  ? `Next due ${formatDate(rule.next_due_on)} · Due to spawn`
                  : `Next due ${formatDate(rule.next_due_on)}`,
              ),
              el("span", null, `Spawned ${rule.spawned_count} items`),
            ),
            toggleErrors[rule.id] ? errorBox(toggleErrors[rule.id]) : null,
            state.user?.role === "admin" || state.user?.role === "manager"
              ? el(
                  "div",
                  { class: "rule-actions" },
                  el(
                    "button",
                    {
                      class: "btn",
                      type: "button",
                      disabled: busy,
                      onclick: () => void toggleActive(rule),
                    },
                    rule.active ? "Pause" : "Activate",
                  ),
                )
              : null,
          );
          return card;
        }),
      ),
    );
    return section;
  }

  function renderNewRuleForm(): HTMLElement {
    const errorSlot = el("div", { class: "form-error-slot" });
    if (formError) errorSlot.appendChild(errorBox(formError));

    const typeSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Type",
        onchange: (event: Event) => {
          drafts.typeId = (event.target as HTMLSelectElement).value;
          updatePreview();
        },
      },
      el("option", { value: "", selected: drafts.typeId === "" }, "Select a type…"),
      state.types.map((type) =>
        el("option", { value: type.id, selected: type.id === drafts.typeId }, type.name),
      ),
    );

    const previewSlot = el("div", { class: "checklist-preview" });
    function updatePreview(): void {
      replaceChildren(previewSlot);
      const type = state.types.find((t) => t.id === drafts.typeId);
      if (!type) {
        previewSlot.appendChild(
          el("p", { class: "muted small" }, "Choose a type to preview the checklist copied onto spawned items."),
        );
        return;
      }
      previewSlot.appendChild(
        el("p", { class: "muted small" }, "Comes from the work type — copied onto each spawned item."),
      );
      if (type.default_checklist.length === 0) {
        previewSlot.appendChild(el("p", { class: "muted small" }, "No checklist steps for this type."));
      } else {
        previewSlot.appendChild(
          el(
            "ol",
            { class: "checklist-preview-list" },
            type.default_checklist.map((label) => el("li", null, label)),
          ),
        );
      }
    }

    const titleInput = el("input", {
      class: "input",
      type: "text",
      placeholder: "e.g. Weekly fire exit check",
      maxLength: 200,
      value: drafts.title,
      oninput: (event: Event) => {
        drafts.title = (event.target as HTMLInputElement).value;
      },
    });
    const subjectInput = el("input", {
      class: "input",
      type: "text",
      placeholder: "Area, asset or location",
      value: drafts.subject,
      oninput: (event: Event) => {
        drafts.subject = (event.target as HTMLInputElement).value;
      },
    });
    const ownerSelect = el(
      "select",
      {
        class: "select",
        "aria-label": "Owner",
        onchange: (event: Event) => {
          drafts.ownerId = (event.target as HTMLSelectElement).value;
        },
      },
      el("option", { value: "", selected: drafts.ownerId === "" }, "Unassigned"),
      state.people.map((person) =>
        el("option", { value: person.id, selected: person.id === drafts.ownerId }, person.name),
      ),
    );
    const intervalInput = el("input", {
      class: "input",
      type: "number",
      min: 1,
      max: 3650,
      step: 1,
      placeholder: "7",
      value: drafts.interval,
      oninput: (event: Event) => {
        drafts.interval = (event.target as HTMLInputElement).value;
      },
    });
    const nextDueInput = el("input", {
      class: "input",
      type: "date",
      required: true,
      value: drafts.nextDue,
      onchange: (event: Event) => {
        drafts.nextDue = (event.target as HTMLInputElement).value;
      },
    });
    const detailsInput = el("textarea", {
      class: "textarea",
      rows: 3,
      placeholder: "Method, notes or context copied onto spawned items",
      value: drafts.details,
      oninput: (event: Event) => {
        drafts.details = (event.target as HTMLTextAreaElement).value;
      },
    });
    const submitButton = el(
      "button",
      { class: "btn btn-primary", type: "submit", disabled: creating },
      creating ? "Creating…" : "Create rule",
    );

    const form = el(
      "form",
      {
        class: "card form-card",
        novalidate: true,
        onsubmit: (event: Event) => {
          event.preventDefault();
          void createRule();
        },
      },
      el("h2", null, "New rule"),
      formNotice ? el("div", { class: "inline-message inline-ok" }, formNotice) : null,
      errorSlot,
      el("div", { class: "field-row" },
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Title ", el("span", { class: "req" }, "*")),
          titleInput,
        ),
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Type ", el("span", { class: "req" }, "*")),
          typeSelect,
        ),
      ),
      el("div", { class: "form-preview-box" }, previewSlot),
      el("div", { class: "field-row" },
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Subject / location"),
          subjectInput,
        ),
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Owner"),
          ownerSelect,
        ),
      ),
      el("div", { class: "field-row" },
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Interval (days) ", el("span", { class: "req" }, "*")),
          intervalInput,
        ),
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Next due date ", el("span", { class: "req" }, "*")),
          nextDueInput,
        ),
      ),
      el("div", { class: "field" },
        el("label", { class: "field-label" }, "Details"),
        detailsInput,
      ),
      el("div", { class: "form-actions" }, submitButton),
    );
    updatePreview();
    return form;
  }

  function dueCount(): number {
    const today = todayStr();
    return rules.filter((rule) => rule.active && rule.next_due_on <= today).length;
  }

  function render(): void {
    clear(container);
    const page = el("div", { class: "page" });
    const role = state.user?.role;
    const canRun = role === "member" || role === "admin" || role === "manager";
    const due = dueCount();
    let runLabel = "Run schedule";
    let runDisabled = false;
    if (running) {
      runLabel = "Running…";
      runDisabled = true;
    } else if (loading && rules.length === 0) {
      runDisabled = true;
    } else if (due === 0) {
      runLabel = "Nothing due now";
      runDisabled = true;
    } else {
      runLabel = `Run schedule · ${due} due`;
    }

    page.appendChild(
      el(
        "header",
        { class: "page-header with-action" },
        el("div", { class: "page-header-text" },
          el("h1", null, "Schedule"),
          el(
            "p",
            { class: "page-sub" },
            "Creates work items for recurring rules that are due today or earlier. Safe to repeat — nothing is duplicated.",
          ),
        ),
        canRun
          ? el(
              "button",
              {
                class: "btn btn-primary schedule-run-btn",
                type: "button",
                disabled: runDisabled,
                onclick: () => void runSchedule(),
              },
              runLabel,
            )
          : null,
      ),
    );

    if (runResult) {
      const created = runResult.created ?? [];
      if (created.length === 0) {
        page.appendChild(
          el(
            "div",
            { class: "banner banner-ok", role: "status" },
            "Nothing due — no items were created for ",
            el("span", { class: "mono" }, runResult.today),
            ".",
          ),
        );
      } else {
        page.appendChild(
          el(
            "div",
            { class: "banner banner-ok", role: "status" },
            el("strong", null, `Created ${created.length} ${created.length === 1 ? "item" : "items"}: `),
            created.map((entry, index) =>
              el(
                "span",
                null,
                index > 0 ? ", " : "",
                el("a", { href: `#/work/${encodeURIComponent(entry.id)}` }, entry.title),
                ` (${formatDate(entry.due_on)})`,
              ),
            ),
          ),
        );
      }
    }
    if (runError) page.appendChild(el("div", { class: "card" }, errorBox(runError)));

    page.appendChild(renderRulesSection());
    if (state.user?.role === "admin" || state.user?.role === "manager") page.appendChild(renderNewRuleForm());
    container.appendChild(page);
  }

  async function load(silent = false): Promise<void> {
    const id = ++requestId;
    if (!silent) {
      loading = true;
      render();
    }
    loadError = "";
    try {
      const data = await api<{ rules: RecurrenceRule[] }>("GET", "/api/recurrences");
      if (id !== requestId) return;
      rules = data.rules;
    } catch (err) {
      if (id !== requestId) return;
      loadError = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
      }
    }
  }

  async function runSchedule(): Promise<void> {
    if (running || dueCount() === 0) return;
    running = true;
    runError = "";
    runResult = null;
    render();
    try {
      const result = await api<RunResult>(
        "POST",
        `/api/recurrences/run${query({ today: todayStr() })}`,
      );
      runResult = result;
      await load(true);
    } catch (err) {
      runError = err instanceof Error ? err.message : String(err);
    } finally {
      running = false;
      render();
    }
  }

  async function toggleActive(rule: RecurrenceRule): Promise<void> {
    if (togglingId) return;
    togglingId = rule.id;
    delete toggleErrors[rule.id];
    render();
    try {
      const updated = await api<RecurrenceRule>(
        "PATCH",
        `/api/recurrences/${encodeURIComponent(rule.id)}`,
        { active: !rule.active },
      );
      rules = rules.map((entry) => (entry.id === updated.id ? updated : entry));
      delete toggleErrors[rule.id];
    } catch (err) {
      toggleErrors[rule.id] = err instanceof Error ? err.message : String(err);
    } finally {
      togglingId = null;
      render();
    }
  }

  async function createRule(): Promise<void> {
    if (creating) return;
    formNotice = "";
    const title = drafts.title.trim();
    const interval = Number(drafts.interval);
    if (!title) {
      formError = "Title is required.";
      render();
      return;
    }
    if (!drafts.typeId) {
      formError = "Type is required.";
      render();
      return;
    }
    if (!Number.isInteger(interval) || interval < 1) {
      formError = "Interval must be a whole number of at least 1 day.";
      render();
      return;
    }
    if (!drafts.nextDue) {
      formError = "Next due date is required.";
      render();
      return;
    }
    creating = true;
    formError = "";
    render();
    try {
      const created = await api<RecurrenceRule>("POST", "/api/recurrences", {
        type_id: drafts.typeId,
        title,
        subject: drafts.subject.trim(),
        details: drafts.details.trim(),
        owner_id: drafts.ownerId || null,
        interval_days: interval,
        next_due_on: drafts.nextDue,
      });
      drafts.title = "";
      drafts.typeId = "";
      drafts.subject = "";
      drafts.ownerId = "";
      drafts.interval = "";
      drafts.nextDue = "";
      drafts.details = "";
      formNotice = `Rule created: ${created.title}`;
      await load(true);
    } catch (err) {
      formError = err instanceof Error ? err.message : String(err);
    } finally {
      creating = false;
      render();
    }
  }

  render();
  void load();
}
