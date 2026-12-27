import { api } from "../api.js";
import { clear, el, errorBox, replaceChildren, type Child } from "../dom.js";
import { activeTeams, state } from "../state.js";
import { fieldControl } from "./fieldControls.js";
import { parseTagInput, validateTags } from "../tags.js";
import type { FieldDef, FieldValue, FieldValues, WorkItem, WorkType } from "../types.js";

type FieldKey = "type" | "title" | "subject" | "owner" | "team" | "due" | "priority" | "details" | "tags";

interface FieldIssue {
  field: FieldKey;
  message: string;
}

interface DynamicField {
  def: FieldDef;
  wrap: HTMLElement;
  input: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
  error: HTMLParagraphElement;
  getValue: () => FieldValue;
}

export function renderNewWork(container: HTMLElement): void {
  clear(container);
  const page = el("div", { class: "page" });

  page.appendChild(
    el(
      "header",
      { class: "page-header" },
      el("a", { class: "back-link", href: "#/work" }, "← All work"),
      el("h1", null, "New work"),
      el("p", { class: "page-sub" }, "Create a work item. Its checklist comes from the chosen work type."),
    ),
  );

  if (state.user?.role === "viewer") {
    page.appendChild(
      el(
        "div",
        { class: "card read-only-card" },
        el("p", null, "Your role can view work but not create it."),
        el("a", { class: "btn btn-quiet", href: "#/work" }, "Back to All work"),
      ),
    );
    container.appendChild(page);
    return;
  }

  const errorSlot = el("div", { class: "form-error-slot", role: "alert" });
  const fieldErrors = {} as Record<FieldKey, HTMLParagraphElement>;
  const fieldControls = {} as Record<FieldKey, HTMLElement>;
  const fieldWraps = {} as Record<FieldKey, HTMLElement>;

  function fieldBox(key: FieldKey, control: HTMLElement, label: Child): HTMLElement {
    const error = el("p", { class: "field-error", id: `new-${key}-error`, hidden: true });
    const wrap = el("div", { class: "field" }, label, control, error);
    fieldErrors[key] = error;
    fieldControls[key] = control;
    fieldWraps[key] = wrap;
    return wrap;
  }

  function clearFieldError(key: FieldKey): void {
    const error = fieldErrors[key];
    error.textContent = "";
    error.hidden = true;
    fieldControls[key].removeAttribute("aria-invalid");
    fieldControls[key].removeAttribute("aria-describedby");
    fieldWraps[key].classList.remove("field-has-error");
  }

  function clearFieldErrors(): void {
    for (const key of Object.keys(fieldErrors) as FieldKey[]) clearFieldError(key);
  }

  function setFieldError(key: FieldKey, message: string): void {
    const error = fieldErrors[key];
    error.textContent = message;
    error.hidden = false;
    fieldControls[key].setAttribute("aria-invalid", "true");
    fieldControls[key].setAttribute("aria-describedby", error.id);
    fieldWraps[key].classList.add("field-has-error");
  }

  function showErrors(issues: FieldIssue[], general: string[] = []): void {
    clearFieldErrors();
    replaceChildren(errorSlot);
    for (const issue of issues) setFieldError(issue.field, issue.message);
    if (general.length > 0) errorSlot.appendChild(errorBox(general.join(" ")));
    const first = issues[0];
    if (first) {
      fieldWraps[first.field].scrollIntoView({ block: "center", behavior: "smooth" });
      fieldControls[first.field].focus({ preventScroll: true });
    } else if (general.length > 0) {
      errorSlot.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }

  function serverIssue(message: string): { field: FieldKey | null; message: string } {
    const text = message.trim() || "Could not create the work item.";
    const lower = text.toLowerCase();
    if (lower.includes("work type")) return { field: "type", message: text };
    if (lower.includes("title")) return { field: "title", message: text };
    if (lower.includes("priority")) return { field: "priority", message: text };
    if (lower.includes("team")) return { field: "team", message: text };
    if (lower.includes("person")) return { field: "owner", message: text };
    if (lower.includes("date")) return { field: "due", message: text };
    if (lower.includes("subject")) return { field: "subject", message: text };
    if (lower.includes("details")) return { field: "details", message: text };
    if (lower.includes("tag")) return { field: "tags", message: text };
    return { field: null, message: text };
  }

  const typeSelect = el(
    "select",
    { class: "select", id: "new-type", required: true },
    el("option", { value: "" }, "Select a type…"),
    state.types.map((type) => el("option", { value: type.id }, type.name)),
  );

  const checklistSlot = el("div", { class: "checklist-preview" });
  const fieldsSlot = el("div", { class: "field", hidden: true });
  const dynamicFields: DynamicField[] = [];

  function clearDynamicError(entry: DynamicField): void {
    entry.error.textContent = "";
    entry.error.hidden = true;
    entry.input.removeAttribute("aria-invalid");
    entry.input.removeAttribute("aria-describedby");
    entry.wrap.classList.remove("field-has-error");
  }

  function setDynamicError(entry: DynamicField, message: string): void {
    entry.error.textContent = message;
    entry.error.hidden = false;
    entry.input.setAttribute("aria-invalid", "true");
    entry.input.setAttribute("aria-describedby", entry.error.id);
    entry.wrap.classList.add("field-has-error");
  }

  function renderTypeFields(type: WorkType | undefined): void {
    replaceChildren(fieldsSlot);
    dynamicFields.length = 0;
    const defs = type?.fields ?? [];
    fieldsSlot.hidden = defs.length === 0;
    if (defs.length === 0) return;
    const hasRequired = defs.some((def) => def.required === true);
    fieldsSlot.appendChild(el("div", { class: "field-label" }, "Fields"));
    fieldsSlot.appendChild(
      el(
        "p",
        { class: "muted small" },
        hasRequired
          ? "Extra details for this work type. Fields marked * are required."
          : "Extra details for this work type (optional).",
      ),
    );
    for (const def of defs) {
      const control = fieldControl(def, undefined, { id: `new-field-${def.key}` });
      const error = el("p", {
        class: "field-error",
        id: `new-field-${def.key}-error`,
        hidden: true,
      });
      control.wrap.appendChild(error);
      const entry: DynamicField = {
        def,
        wrap: control.wrap,
        input: control.input,
        error,
        getValue: control.getValue,
      };
      control.input.addEventListener("input", () => clearDynamicError(entry));
      control.input.addEventListener("change", () => clearDynamicError(entry));
      dynamicFields.push(entry);
      fieldsSlot.appendChild(control.wrap);
    }
  }

  function collectMissingFields(): DynamicField[] {
    const missing: DynamicField[] = [];
    for (const entry of dynamicFields) {
      clearDynamicError(entry);
      if (!entry.def.required) continue;
      const value = entry.getValue();
      const empty =
        value === null || value === undefined || (typeof value === "string" && value.trim() === "");
      if (empty) {
        setDynamicError(entry, "Required.");
        missing.push(entry);
      }
    }
    return missing;
  }

  function collectFieldValues(): FieldValues {
    const values: FieldValues = {};
    for (const entry of dynamicFields) {
      const value = entry.getValue();
      if (value === null || value === undefined) continue;
      if (typeof value === "string") {
        const trimmed = value.trim();
        if (trimmed === "") continue;
        values[entry.def.key] = trimmed;
      } else {
        values[entry.def.key] = value;
      }
    }
    return values;
  }

  function updatePreview(): void {
    const type = state.types.find((t) => t.id === typeSelect.value);
    renderTypeFields(type);
    replaceChildren(checklistSlot);
    if (!type) {
      checklistSlot.appendChild(
        el("p", { class: "muted" }, "Choose a type to preview its default checklist."),
      );
      return;
    }
    checklistSlot.appendChild(
      el("p", { class: "muted small" }, "Comes from the work type — copied onto the new item."),
    );
    if (type.default_checklist.length === 0) {
      checklistSlot.appendChild(el("p", { class: "muted" }, "This type has no checklist steps."));
    } else {
      checklistSlot.appendChild(
        el(
          "ol",
          { class: "checklist-preview-list" },
          type.default_checklist.map((label) => el("li", null, label)),
        ),
      );
    }
    if (type.require_photo) {
      checklistSlot.appendChild(
        el(
          "p",
          { class: "muted small photo-required-note" },
          "A photo is required to complete this work. Add it on the item page after creating.",
        ),
      );
    }
    if (type.require_signoff) {
      checklistSlot.appendChild(
        el(
          "p",
          { class: "muted small signoff-required-note" },
          "This type requires sign-off: after completion the item stays unverified until a verifier signs off on the item page.",
        ),
      );
    }
  }
  typeSelect.addEventListener("change", updatePreview);

  const titleInput = el("input", {
    class: "input",
    id: "new-title",
    type: "text",
    required: true,
    maxLength: 200,
    placeholder: "What needs to be done?",
  });

  const subjectInput = el("input", {
    class: "input",
    id: "new-subject",
    type: "text",
    placeholder: "Area, asset or location",
  });

  const assetSelect = el(
    "select",
    { class: "select", id: "new-asset" },
    el("option", { value: "" }, "No asset"),
    state.assets
      .filter((asset) => asset.active !== false)
      .map((asset) => el("option", { value: asset.id }, asset.path || asset.name)),
  );

  const ownerSelect = el(
    "select",
    { class: "select", id: "new-owner" },
    el("option", { value: "" }, "Unassigned"),
    state.people.map((person) =>
      el(
        "option",
        { value: person.id },
        person.name,
      ),
    ),
  );

  const teamSelect = el(
    "select",
    { class: "select", id: "new-team" },
    el("option", { value: "" }, "No team"),
    activeTeams().map((team) => el("option", { value: team.id }, team.name)),
  );

  const dueInput = el("input", { class: "input", id: "new-due", type: "date" });

  const prioritySelect = el(
    "select",
    { class: "select", id: "new-priority" },
    el("option", { value: "low" }, "Low"),
    el("option", { value: "normal", selected: true }, "Normal"),
    el("option", { value: "high" }, "High"),
  );

  const tagsInput = el("input", {
    class: "input",
    id: "new-tags",
    type: "text",
    maxLength: 300,
    placeholder: "e.g. safety, urgent (comma-separated)",
  });

  const detailsInput = el("textarea", {
    class: "textarea",
    id: "new-details",
    rows: 4,
    placeholder: "Notes, method, parts or context",
  });

  const submitButton = el("button", { class: "btn btn-primary", type: "submit" }, "Create work item");

  const form = el(
    "form",
    {
      class: "card form-card",
      novalidate: true,
      onsubmit: (event: Event) => {
        event.preventDefault();
        void submit();
      },
    },
    errorSlot,
    fieldBox(
      "type",
      typeSelect,
      el("label", { class: "field-label", for: "new-type" }, "Type ", el("span", { class: "req" }, "*")),
    ),
    fieldBox(
      "title",
      titleInput,
      el("label", { class: "field-label", for: "new-title" }, "Title ", el("span", { class: "req" }, "*")),
    ),
    fieldBox(
      "subject",
      subjectInput,
      el("label", { class: "field-label", for: "new-subject" }, "Subject / location"),
    ),
    el(
      "div",
      { class: "field" },
      el("label", { class: "field-label", for: "new-asset" }, "Asset"),
      assetSelect,
    ),
    el(
      "div",
      { class: "field-row" },
      fieldBox(
        "owner",
        ownerSelect,
        el("label", { class: "field-label", for: "new-owner" }, "Owner"),
      ),
      fieldBox(
        "team",
        teamSelect,
        el("label", { class: "field-label", for: "new-team" }, "Team"),
      ),
    ),
    el(
      "div",
      { class: "field-row" },
      fieldBox(
        "due",
        dueInput,
        el("label", { class: "field-label", for: "new-due" }, "Due date"),
      ),
      fieldBox(
        "priority",
        prioritySelect,
        el("label", { class: "field-label", for: "new-priority" }, "Priority"),
      ),
    ),
    el("div", { class: "field" },
      el("div", { class: "field-label" }, "Checklist preview"),
      checklistSlot,
    ),
    fieldsSlot,
    fieldBox(
      "tags",
      tagsInput,
      el("label", { class: "field-label", for: "new-tags" }, "Tags"),
    ),
    fieldBox(
      "details",
      detailsInput,
      el("label", { class: "field-label", for: "new-details" }, "Details"),
    ),
    el("div", { class: "form-actions" },
      submitButton,
      el("a", { class: "btn btn-quiet", href: "#/work" }, "Cancel"),
    ),
  );

  for (const key of Object.keys(fieldControls) as FieldKey[]) {
    const clearThis = (): void => {
      if (fieldControls[key].getAttribute("aria-invalid") === "true") clearFieldError(key);
    };
    fieldControls[key].addEventListener("input", clearThis);
    fieldControls[key].addEventListener("change", clearThis);
  }

  async function submit(): Promise<void> {
    const issues: FieldIssue[] = [];
    const typeId = typeSelect.value;
    const title = titleInput.value.trim();
    const parsedTags = parseTagInput(tagsInput.value);
    const tagError = validateTags(parsedTags);
    if (!typeId) issues.push({ field: "type", message: "Choose a work type." });
    if (!title) issues.push({ field: "title", message: "Title is required." });
    if (tagError) issues.push({ field: "tags", message: tagError });
    const missingFields = collectMissingFields();
    if (issues.length > 0) {
      showErrors(issues);
      return;
    }
    if (missingFields.length > 0) {
      clearFieldErrors();
      replaceChildren(errorSlot);
      errorSlot.appendChild(errorBox("Fill in the required fields marked *."));
      const first = missingFields[0];
      first.wrap.scrollIntoView({ block: "center", behavior: "smooth" });
      first.input.focus({ preventScroll: true });
      return;
    }
    clearFieldErrors();
    replaceChildren(errorSlot);
    submitButton.disabled = true;
    const originalLabel = submitButton.textContent;
    submitButton.textContent = "Creating…";
    try {
      const fieldValues = collectFieldValues();
      const payload: Record<string, unknown> = {
        type_id: typeId,
        title,
        subject: subjectInput.value.trim(),
        details: detailsInput.value.trim(),
        owner_id: ownerSelect.value || null,
        team_id: teamSelect.value || null,
        asset_id: assetSelect.value || null,
        due_on: dueInput.value || null,
        priority: prioritySelect.value,
      };
      if (Object.keys(fieldValues).length > 0) payload.field_values = fieldValues;
      if (parsedTags.length > 0) payload.tags = parsedTags;
      const created = await api<WorkItem>("POST", "/api/items", payload);
      window.location.hash = `#/work/${encodeURIComponent(created.id)}`;
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      const mapped = serverIssue(message);
      if (mapped.field) showErrors([{ field: mapped.field, message: mapped.message }]);
      else showErrors([], [mapped.message]);
      submitButton.disabled = false;
      submitButton.textContent = originalLabel ?? "Create work item";
    }
  }

  updatePreview();
  page.appendChild(form);
  container.appendChild(page);
}
