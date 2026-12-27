import { api } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { formatDate, plural } from "../format.js";
import { state } from "../state.js";
import { FIELD_KIND_LABELS, fieldChips } from "./fieldControls.js";
import type { FieldDef, FieldKind, WorkType } from "../types.js";

const MAX_FIELDS = 20;
const FIELD_KINDS: FieldKind[] = ["text", "number", "select", "textarea"];

interface FieldDraft {
  label: string;
  key: string;
  kind: FieldKind;
  required: boolean;
  unit: string;
  min: string;
  max: string;
  options: string;
}

function newFieldDraft(): FieldDraft {
  return { label: "", key: "", kind: "text", required: false, unit: "", min: "", max: "", options: "" };
}

function slugify(label: string): string {
  let slug = label
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  if (/^[0-9]/.test(slug)) slug = `f_${slug}`;
  return slug.slice(0, 40);
}

export function renderTypes(container: HTMLElement): void {
  const canManageTypes =
    state.user?.role === "admin" || state.user?.role === "manager";
  if (!canManageTypes) {
    clear(container);
    const page = el("div", { class: "page" });
    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Types"),
        el(
          "p",
          { class: "page-sub" },
          "Work types define checklists and default recurrence per company.",
        ),
      ),
    );
    page.appendChild(
      el(
        "div",
        { class: "card read-only-card" },
        el("h2", null, "Admin only"),
        el("p", { class: "muted" }, "Only admins can view work types."),
      ),
    );
    container.appendChild(page);
    return;
  }

  let types: WorkType[] = [];
  let loading = true;
  let loadError = "";
  let creating = false;
  let formError = "";
  let formNotice = "";
  let requestId = 0;
  let fieldDrafts: FieldDraft[] = [];
  let fieldRowErrors: string[] = [];
  let fieldsError = "";
  const signoffBusy: Record<string, boolean> = {};
  const signoffErrors: Record<string, string> = {};

  const drafts = {
    name: "",
    description: "",
    checklist: "",
    days: "",
    requirePhoto: false,
    requireSignoff: false,
  };

  function renderTypesList(): HTMLElement {
    const section = el("section", { class: "types-section" });
    if (loading && types.length === 0) {
      section.appendChild(el("div", { class: "card loading-card" }, "Loading work types…"));
      return section;
    }
    if (loadError) section.appendChild(el("div", { class: "card" }, errorBox(loadError)));
    if (types.length === 0 && !loadError) {
      section.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el(
            "p",
            { class: "empty-state" },
            canManageTypes
              ? "No work types yet. Create one below."
              : "No work types yet.",
          ),
        ),
      );
      return section;
    }
    section.appendChild(
      el(
        "div",
        { class: "type-grid" },
        types.map((type) => {
          const checklist = type.default_checklist ?? [];
          const fields = type.fields ?? [];
          const card = el(
            "article",
            { class: "card type-card" },
            el(
              "div",
              { class: "type-card-head" },
              el("h2", { class: "type-name" }, type.name),
              type.require_photo || type.require_signoff
                ? el(
                    "div",
                    { class: "type-card-badges" },
                    type.require_photo
                      ? el("span", { class: "badge photo-required-badge" }, "Photo required")
                      : null,
                    type.require_signoff
                      ? el("span", { class: "badge signoff-required-badge" }, "Sign-off required")
                      : null,
                  )
                : null,
            ),
            type.description
              ? el("p", { class: "type-description" }, type.description)
              : el("p", { class: "muted small" }, "No description"),
            el("div", { class: "field-label" }, "Default checklist"),
            checklist.length
              ? el(
                  "ol",
                  { class: "checklist-chips" },
                  checklist.map((label) => el("li", { class: "step-chip" }, label)),
                )
              : el("p", { class: "muted small" }, "No checklist steps"),
            el("div", { class: "field-label" }, "Fields"),
            fields.length
              ? el("div", { class: "checklist-chips" }, fieldChips(fields))
              : el("p", { class: "muted small" }, "No custom fields"),
            type.require_signoff
              ? el(
                  "p",
                  { class: "type-signoff-line muted small" },
                  "Requires sign-off after completion.",
                )
              : null,
            el(
              "p",
              { class: "type-meta" },
              type.default_recurrence_days
                ? `Default recurrence: every ${type.default_recurrence_days} days`
                : "Default recurrence: None",
            ),
            el(
              "p",
              { class: "type-counts muted small" },
              `${plural(type.open_count ?? 0, "open item")} · ${type.item_count ?? 0} total`,
            ),
          );
          if (state.user?.role === "admin") {
            const busy = !!signoffBusy[type.id];
            const signoffError = signoffErrors[type.id] ?? "";
            const checkbox = el("input", {
              type: "checkbox",
              checked: type.require_signoff === true,
              disabled: busy,
              "aria-label": `Require sign-off for ${type.name}`,
              onchange: (event: Event) => {
                void toggleSignoff(type, (event.target as HTMLInputElement).checked);
              },
            });
            card.appendChild(
              el(
                "div",
                { class: "field type-signoff-toggle" },
                el(
                  "label",
                  { class: "check-label" },
                  checkbox,
                  el("span", null, busy ? "Saving…" : "Require sign-off"),
                ),
                signoffError
                  ? el("p", { class: "field-error", role: "alert" }, signoffError)
                  : null,
              ),
            );
          }
          return card;
        }),
      ),
    );
    return section;
  }

  async function toggleSignoff(type: WorkType, next: boolean): Promise<void> {
    if (signoffBusy[type.id]) return;
    signoffBusy[type.id] = true;
    signoffErrors[type.id] = "";
    render();
    try {
      const res = await api<WorkType | { type?: WorkType } | null>(
        "PATCH",
        `/api/types/${encodeURIComponent(type.id)}`,
        { require_signoff: next },
      );
      const updated =
        res && "type" in res && res.type ? res.type : (res as WorkType | null);
      types = types.map((entry) =>
        entry.id === type.id
          ? {
              ...entry,
              ...(updated ?? {}),
              require_signoff:
                typeof updated?.require_signoff === "boolean"
                  ? updated.require_signoff
                  : next,
            }
          : entry,
      );
      state.types = types;
    } catch (err) {
      signoffErrors[type.id] = err instanceof Error ? err.message : String(err);
    } finally {
      delete signoffBusy[type.id];
      render();
    }
  }

  function renderFieldRow(draft: FieldDraft, index: number): HTMLElement {
    const error = fieldRowErrors[index] ?? "";
    const base = `new-field-${index}`;
    const labelInput = el("input", {
      class: "input",
      id: `${base}-label`,
      type: "text",
      maxLength: 80,
      placeholder: "e.g. Pressure",
      value: draft.label,
      oninput: (event: Event) => {
        draft.label = (event.target as HTMLInputElement).value;
      },
    });
    const keyInput = el("input", {
      class: "input",
      id: `${base}-key`,
      type: "text",
      maxLength: 40,
      placeholder: "auto from label",
      value: draft.key,
      oninput: (event: Event) => {
        draft.key = (event.target as HTMLInputElement).value;
      },
    });
    const kindSelect = el(
      "select",
      {
        class: "select",
        id: `${base}-kind`,
        onchange: (event: Event) => {
          draft.kind = (event.target as HTMLSelectElement).value as FieldKind;
          fieldRowErrors[index] = "";
          fieldsError = "";
          render();
        },
      },
      FIELD_KINDS.map((kind) =>
        el("option", { value: kind, selected: draft.kind === kind }, FIELD_KIND_LABELS[kind]),
      ),
    );
    const requiredCheckbox = el("input", {
      id: `${base}-required`,
      type: "checkbox",
      checked: draft.required,
      onchange: (event: Event) => {
        draft.required = (event.target as HTMLInputElement).checked;
      },
    });

    const kindExtras: (HTMLElement | null)[] = [];
    if (draft.kind === "number") {
      const unitInput = el("input", {
        class: "input",
        id: `${base}-unit`,
        type: "text",
        maxLength: 20,
        placeholder: "e.g. bar",
        value: draft.unit,
        oninput: (event: Event) => {
          draft.unit = (event.target as HTMLInputElement).value;
        },
      });
      const minInput = el("input", {
        class: "input",
        id: `${base}-min`,
        type: "number",
        step: "any",
        placeholder: "Optional",
        value: draft.min,
        oninput: (event: Event) => {
          draft.min = (event.target as HTMLInputElement).value;
        },
      });
      const maxInput = el("input", {
        class: "input",
        id: `${base}-max`,
        type: "number",
        step: "any",
        placeholder: "Optional",
        value: draft.max,
        oninput: (event: Event) => {
          draft.max = (event.target as HTMLInputElement).value;
        },
      });
      kindExtras.push(
        el(
          "div",
          { class: "field-row" },
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label", for: `${base}-unit` }, "Unit"),
            unitInput,
          ),
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label", for: `${base}-min` }, "Min (pass range)"),
            minInput,
          ),
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label", for: `${base}-max` }, "Max (pass range)"),
            maxInput,
          ),
        ),
      );
    }
    if (draft.kind === "select") {
      const optionsInput = el("input", {
        class: "input",
        id: `${base}-options`,
        type: "text",
        placeholder: "e.g. OK, Needs attention, Fail",
        value: draft.options,
        oninput: (event: Event) => {
          draft.options = (event.target as HTMLInputElement).value;
        },
      });
      kindExtras.push(
        el(
          "div",
          { class: "field" },
          el(
            "label",
            { class: "field-label", for: `${base}-options` },
            "Options (comma-separated) ",
            el("span", { class: "req" }, "*"),
          ),
          optionsInput,
          el("p", { class: "muted small" }, "1–20 unique options, 40 characters max each."),
        ),
      );
    }

    return el(
      "div",
      { class: "form-preview-box form-card", dataset: { fieldRow: String(index) } },
      el(
        "div",
        { class: "field-row" },
        el(
          "div",
          { class: "field" },
          el(
            "label",
            { class: "field-label", for: `${base}-label` },
            "Label ",
            el("span", { class: "req" }, "*"),
          ),
          labelInput,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: `${base}-key` }, "Key (optional)"),
          keyInput,
        ),
      ),
      el(
        "div",
        { class: "field-row" },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: `${base}-kind` }, "Kind"),
          kindSelect,
        ),
        el(
          "label",
          { class: "check-label", for: `${base}-required` },
          requiredCheckbox,
          el("span", null, "Required"),
        ),
      ),
      kindExtras,
      el(
        "div",
        { class: "form-actions" },
        el(
          "button",
          {
            class: "btn btn-danger",
            type: "button",
            onclick: () => {
              fieldDrafts.splice(index, 1);
              fieldRowErrors = [];
              fieldsError = "";
              render();
            },
          },
          "Remove",
        ),
      ),
      error ? el("p", { class: "field-error", role: "alert" }, error) : null,
    );
  }

  function validateFields(): { fields: FieldDef[]; errors: string[] } {
    const errors: string[] = [];
    const fields: FieldDef[] = [];
    const seen = new Set<string>();
    fieldDrafts.forEach((draft, index) => {
      const rowErrors: string[] = [];
      const label = draft.label.trim();
      if (!label) rowErrors.push("Label is required.");
      else if (label.length > 80) rowErrors.push("Label must be 80 characters or fewer.");
      let key = draft.key.trim().toLowerCase();
      if (!key) key = slugify(label);
      if (!key) rowErrors.push("Key is required.");
      else if (!/^[a-z][a-z0-9_]*$/.test(key))
        rowErrors.push("Key must start with a letter and use lowercase letters, digits or underscores.");
      else if (key.length > 40) rowErrors.push("Key must be 40 characters or fewer.");
      else if (seen.has(key)) rowErrors.push(`Duplicate key "${key}".`);
      const keyOk = key !== "" && /^[a-z][a-z0-9_]*$/.test(key) && key.length <= 40;
      if (keyOk) seen.add(key);

      let unit: string | undefined;
      let min: number | undefined;
      let max: number | undefined;
      let options: string[] | undefined;
      if (draft.kind === "number") {
        unit = draft.unit.trim() || undefined;
        if (unit && unit.length > 20) rowErrors.push("Unit must be 20 characters or fewer.");
        const rawMin = draft.min.trim();
        const rawMax = draft.max.trim();
        if (rawMin !== "") {
          const parsed = Number(rawMin);
          if (!Number.isFinite(parsed)) rowErrors.push("Min must be a number.");
          else min = parsed;
        }
        if (rawMax !== "") {
          const parsed = Number(rawMax);
          if (!Number.isFinite(parsed)) rowErrors.push("Max must be a number.");
          else max = parsed;
        }
        if (min !== undefined && max !== undefined && min > max)
          rowErrors.push("Min must be less than or equal to max.");
      } else if (draft.kind === "select") {
        const opts = draft.options
          .split(",")
          .map((option) => option.trim())
          .filter((option) => option !== "");
        options = opts;
        if (opts.length === 0) rowErrors.push("Add at least one option (comma-separated).");
        else if (opts.length > 20) rowErrors.push("At most 20 options are allowed.");
        else if (opts.some((option) => option.length > 40))
          rowErrors.push("Options must be 40 characters or fewer.");
        else if (new Set(opts).size !== opts.length) rowErrors.push("Options must be unique.");
      }

      errors[index] = rowErrors.join(" ");
      if (rowErrors.length === 0) {
        const def: FieldDef = { key, label, kind: draft.kind, required: draft.required };
        if (draft.kind === "number") {
          if (unit) def.unit = unit;
          if (min !== undefined) def.min = min;
          if (max !== undefined) def.max = max;
        } else if (draft.kind === "select" && options) {
          def.options = options;
        }
        fields.push(def);
      }
    });
    return { fields, errors };
  }

  function renderFieldsBuilder(): HTMLElement {
    const addButton = el(
      "button",
      {
        class: "btn btn-ghost",
        type: "button",
        disabled: fieldDrafts.length >= MAX_FIELDS,
        onclick: () => {
          if (fieldDrafts.length >= MAX_FIELDS) return;
          fieldDrafts.push(newFieldDraft());
          fieldRowErrors = [];
          fieldsError = "";
          render();
        },
      },
      "Add field",
    );
    return el(
      "div",
      { class: "field" },
      el("div", { class: "field-label" }, `Fields (optional) · ${fieldDrafts.length}/${MAX_FIELDS}`),
      el(
        "p",
        { class: "muted small" },
        "Custom readings or choices recorded on each item of this type.",
      ),
      fieldDrafts.length
        ? el(
            "div",
            { class: "form-card" },
            fieldDrafts.map((draft, index) => renderFieldRow(draft, index)),
          )
        : el("p", { class: "muted small" }, "No fields yet."),
      el(
        "div",
        { class: "form-actions" },
        addButton,
        fieldDrafts.length >= MAX_FIELDS
          ? el("span", { class: "muted small" }, "Maximum of 20 fields reached.")
          : null,
      ),
      fieldsError ? el("p", { class: "field-error", role: "alert" }, fieldsError) : null,
    );
  }

  function renderForm(): HTMLElement {
    const errorSlot = el("div", { class: "form-error-slot" });
    if (formError) errorSlot.appendChild(errorBox(formError));

    const nameInput = el("input", {
      class: "input",
      type: "text",
      placeholder: "e.g. Safety walk",
      maxLength: 80,
      value: drafts.name,
      oninput: (event: Event) => {
        drafts.name = (event.target as HTMLInputElement).value;
      },
    });
    const descriptionInput = el("input", {
      class: "input",
      type: "text",
      placeholder: "What this type of work covers",
      value: drafts.description,
      oninput: (event: Event) => {
        drafts.description = (event.target as HTMLInputElement).value;
      },
    });
    const checklistInput = el("textarea", {
      class: "textarea",
      rows: 4,
      placeholder: "One checklist step per line",
      value: drafts.checklist,
      oninput: (event: Event) => {
        drafts.checklist = (event.target as HTMLTextAreaElement).value;
      },
    });
    const daysInput = el("input", {
      class: "input",
      type: "number",
      min: 1,
      max: 3650,
      step: 1,
      placeholder: "Optional, e.g. 30",
      value: drafts.days,
      oninput: (event: Event) => {
        drafts.days = (event.target as HTMLInputElement).value;
      },
    });
    const photoCheckbox = el("input", {
      type: "checkbox",
      checked: drafts.requirePhoto,
      onchange: (event: Event) => {
        drafts.requirePhoto = (event.target as HTMLInputElement).checked;
      },
    });
    const signoffCheckbox = el("input", {
      type: "checkbox",
      checked: drafts.requireSignoff,
      onchange: (event: Event) => {
        drafts.requireSignoff = (event.target as HTMLInputElement).checked;
      },
    });
    const submitButton = el(
      "button",
      { class: "btn btn-primary", type: "submit", disabled: creating },
      creating ? "Creating…" : "Create type",
    );

    return el(
      "form",
      {
        class: "card form-card",
        novalidate: true,
        onsubmit: (event: Event) => {
          event.preventDefault();
          void createType();
        },
      },
      el("h2", null, "New type"),
      formNotice ? el("div", { class: "inline-message inline-ok" }, formNotice) : null,
      errorSlot,
      el("div", { class: "field-row" },
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Name ", el("span", { class: "req" }, "*")),
          nameInput,
        ),
        el("div", { class: "field" },
          el("label", { class: "field-label" }, "Default recurrence (days)"),
          daysInput,
        ),
      ),
      el("div", { class: "field" },
        el("label", { class: "field-label" }, "Description"),
        descriptionInput,
      ),
      el("div", { class: "field" },
        el("label", { class: "field-label" }, "Checklist items (one label per line)"),
        checklistInput,
      ),
      el("div", { class: "field" },
        el(
          "label",
          { class: "check-label" },
          photoCheckbox,
          el("span", null, "Photo required to complete"),
        ),
      ),
      el("div", { class: "field" },
        el(
          "label",
          { class: "check-label" },
          signoffCheckbox,
          el("span", null, "Require sign-off after completion"),
        ),
      ),
      renderFieldsBuilder(),
      el("div", { class: "form-actions" }, submitButton),
    );
  }

  function render(): void {
    clear(container);
    const page = el("div", { class: "page" });

    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Types"),
        el(
          "p",
          { class: "page-sub" },
          "Work types define checklists and default recurrence per company.",
        ),
      ),
    );

    page.appendChild(renderTypesList());
    page.appendChild(renderForm());
    container.appendChild(page);
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    render();
    try {
      const data = await api<{ types: WorkType[] }>("GET", "/api/types");
      if (id !== requestId) return;
      types = data.types;
      state.types = data.types;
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

  async function createType(): Promise<void> {
    if (creating) return;
    formNotice = "";
    const name = drafts.name.trim();
    if (!name) {
      formError = "Name is required.";
      render();
      return;
    }
    let days: number | null = null;
    if (drafts.days.trim() !== "") {
      const parsed = Number(drafts.days);
      if (!Number.isInteger(parsed) || parsed < 1 || parsed > 3650) {
        formError = "Default recurrence must be a whole number of days (1–3650) or empty.";
        render();
        return;
      }
      days = parsed;
    }
    const checklist = drafts.checklist
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
    const { fields, errors } = validateFields();
    if (errors.some((message) => message !== "")) {
      fieldRowErrors = errors;
      fieldsError = "Fix the highlighted fields.";
      formError = "";
      render();
      return;
    }
    fieldRowErrors = [];
    fieldsError = "";

    creating = true;
    formError = "";
    render();
    try {
      const payload: Record<string, unknown> = {
        name,
        description: drafts.description.trim(),
        default_checklist: checklist,
        default_recurrence_days: days,
        require_photo: drafts.requirePhoto,
        require_signoff: drafts.requireSignoff,
      };
      if (fields.length > 0) payload.fields = fields;
      const created = await api<WorkType>("POST", "/api/types", payload);
      drafts.name = "";
      drafts.description = "";
      drafts.checklist = "";
      drafts.days = "";
      drafts.requirePhoto = false;
      drafts.requireSignoff = false;
      fieldDrafts = [];
      fieldRowErrors = [];
      fieldsError = "";
      formNotice = `Type created: ${created.name} (${formatDate(created.created_at)})`;
      await load();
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
