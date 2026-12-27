import { api } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { activeTeams, loadTeams, memberScopeHint, state } from "../state.js";

interface AdminPerson {
  id: string;
  name: string;
  title?: string | null;
  email?: string | null;
  active?: boolean;
  team_id?: string | null;
  team_name?: string | null;
  linked_user_id?: string | null;
  open_count?: number | null;
  overdue_count?: number | null;
}

interface EditDraft {
  name: string;
  title: string;
  email: string;
  teamId: string;
  active: boolean;
}

function countValue(person: AdminPerson, key: "open_count" | "overdue_count"): number | null {
  const raw = (person as unknown as Record<string, unknown>)[key];
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

function countText(value: number | null): string {
  return value === null ? "—" : String(value);
}

function isTeamInactive(teamId: string | null | undefined): boolean {
  if (!teamId) return false;
  return state.teams.some((team) => team.id === teamId && team.active === false);
}

export function renderWorkers(container: HTMLElement): void {
  let people: AdminPerson[] = [];
  let loading = true;
  let loadError = "";
  let showInactive = false;
  let requestId = 0;

  const role: string = state.user?.role ?? "";
  const canEdit = role === "admin" || role === "manager";
  const canToggleInactive = canEdit;

  let creating = false;
  let createError = "";
  const newDraft = { name: "", title: "", email: "", teamId: "" };

  let editingId: string | null = null;
  let editDraft: EditDraft | null = null;
  let editError = "";
  let savingEdit = false;
  const toggling: Record<string, boolean> = {};
  const toggleError: Record<string, string> = {};

  const page = el("div", { class: "page" });
  const scopeHint = memberScopeHint("workers");
  page.appendChild(
    el(
      "header",
      { class: "page-header" },
      el("h1", null, "Workers"),
      el("p", { class: "page-sub" }, "People, teams and open work."),
      scopeHint
        ? el("p", { class: "muted small member-scope-hint" }, scopeHint)
        : null,
    ),
  );

  const listHost = el("div", { class: "workers-list-host" });
  const addHost = el("div", { class: "workers-add-host" });

  if (canToggleInactive) {
    const checkbox = el("input", {
      type: "checkbox",
      checked: showInactive,
      onchange: (event: Event) => {
        showInactive = (event.target as HTMLInputElement).checked;
        renderList();
      },
    });
    page.appendChild(
      el(
        "div",
        { class: "workers-toolbar" },
        el("label", { class: "check-label" }, checkbox, " Inactive"),
      ),
    );
  }

  function teamOptions(selectedId: string, fallbackName?: string | null): HTMLElement[] {
    const active = activeTeams();
    const options: HTMLElement[] = [
      el("option", { value: "", selected: selectedId === "" }, "No team"),
    ];
    for (const team of active) {
      options.push(
        el("option", { value: team.id, selected: team.id === selectedId }, team.name),
      );
    }
    if (selectedId && !active.some((team) => team.id === selectedId)) {
      const known = state.teams.find((team) => team.id === selectedId);
      const label = known ? `${known.name} (inactive)` : fallbackName || "Current team";
      options.push(el("option", { value: selectedId, selected: true }, label));
    }
    return options;
  }

  function startEdit(person: AdminPerson): void {
    if (!canEdit) return;
    editingId = person.id;
    editDraft = {
      name: person.name ?? "",
      title: person.title ?? "",
      email: person.email ?? "",
      teamId: person.team_id ?? "",
      active: person.active !== false,
    };
    editError = "";
    savingEdit = false;
    renderList();
  }

  function closeEdit(): void {
    editingId = null;
    editDraft = null;
    editError = "";
    savingEdit = false;
    renderList();
  }

  async function saveEdit(person: AdminPerson): Promise<void> {
    if (savingEdit || !editDraft) return;
    const draft = editDraft;
    const name = draft.name.trim();
    if (!name) {
      editError = "Name is required.";
      renderList();
      return;
    }
    savingEdit = true;
    editError = "";
    renderList();
    try {
      await api("PATCH", `/api/admin/people/${encodeURIComponent(person.id)}`, {
        name,
        title: draft.title.trim() || null,
        email: draft.email.trim() || null,
        team_id: draft.teamId || null,
        active: draft.active,
      });
      editingId = null;
      editDraft = null;
      editError = "";
      savingEdit = false;
      renderList();
      await loadPeople();
    } catch (err) {
      savingEdit = false;
      editError = err instanceof Error ? err.message : String(err);
      renderList();
    }
  }

  async function toggleActive(person: AdminPerson): Promise<void> {
    if (!canEdit || toggling[person.id]) return;
    const activate = person.active === false;
    if (!window.confirm(activate ? `Activate ${person.name}?` : `Deactivate ${person.name}?`)) {
      return;
    }
    toggling[person.id] = true;
    delete toggleError[person.id];
    renderList();
    try {
      await api("PATCH", `/api/admin/people/${encodeURIComponent(person.id)}`, {
        active: activate,
      });
      delete toggling[person.id];
      if (editingId === person.id && editDraft) editDraft.active = activate;
      renderList();
      await loadPeople();
    } catch (err) {
      delete toggling[person.id];
      toggleError[person.id] = err instanceof Error ? err.message : String(err);
      renderList();
    }
  }

  function editForm(person: AdminPerson): HTMLElement | null {
    if (!canEdit || editingId !== person.id || !editDraft) return null;
    const draft = editDraft;
    const teamSelect = el(
      "select",
      {
        class: "select",
        id: "edit-worker-team",
        disabled: savingEdit,
        onchange: (event: Event) => {
          if (editDraft) editDraft.teamId = (event.target as HTMLSelectElement).value;
        },
      },
      teamOptions(draft.teamId, person.team_name),
    );
    return el(
      "form",
      {
        class: "form-card worker-edit",
        novalidate: true,
        onsubmit: (event: Event) => {
          event.preventDefault();
          void saveEdit(person);
        },
      },
      editError ? el("div", { class: "form-error-slot" }, errorBox(editError)) : null,
      el(
        "div",
        { class: "field-row" },
        el(
          "div",
          { class: "field" },
          el(
            "label",
            { class: "field-label", for: "edit-worker-name" },
            "Name ",
            el("span", { class: "req" }, "*"),
          ),
          el("input", {
            class: "input",
            id: "edit-worker-name",
            type: "text",
            value: draft.name,
            maxLength: 100,
            disabled: savingEdit,
            oninput: (event: Event) => {
              if (editDraft) editDraft.name = (event.target as HTMLInputElement).value;
            },
          }),
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "edit-worker-title" }, "Title"),
          el("input", {
            class: "input",
            id: "edit-worker-title",
            type: "text",
            value: draft.title,
            maxLength: 100,
            disabled: savingEdit,
            oninput: (event: Event) => {
              if (editDraft) editDraft.title = (event.target as HTMLInputElement).value;
            },
          }),
        ),
      ),
      el(
        "div",
        { class: "field-row" },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "edit-worker-email" }, "Email"),
          el("input", {
            class: "input",
            id: "edit-worker-email",
            type: "email",
            value: draft.email,
            disabled: savingEdit,
            oninput: (event: Event) => {
              if (editDraft) editDraft.email = (event.target as HTMLInputElement).value;
            },
          }),
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "edit-worker-team" }, "Team"),
          teamSelect,
        ),
      ),
      el(
        "label",
        { class: "check-label" },
        el("input", {
          type: "checkbox",
          id: "edit-worker-active",
          checked: draft.active,
          disabled: savingEdit,
          onchange: (event: Event) => {
            if (editDraft) editDraft.active = (event.target as HTMLInputElement).checked;
          },
        }),
        " Active",
      ),
      el(
        "div",
        { class: "form-actions" },
        el(
          "button",
          { class: "btn btn-primary", type: "submit", disabled: savingEdit },
          savingEdit ? "Saving…" : "Save changes",
        ),
        el(
          "button",
          { class: "btn btn-quiet", type: "button", disabled: savingEdit, onclick: closeEdit },
          "Cancel",
        ),
      ),
    );
  }

  function workerCard(person: AdminPerson): HTMLElement {
    const base = `#/work?owner_id=${encodeURIComponent(person.id)}`;
    const openHref = `${base}&view=open`;
    const overdueHref = `${base}&view=overdue`;
    const isActive = person.active !== false;
    const hasLogin = person.linked_user_id !== null && person.linked_user_id !== undefined;
    const editing = canEdit && editingId === person.id;
    const busy = toggling[person.id] === true;
    const openCount = countValue(person, "open_count");
    const overdueCount = countValue(person, "overdue_count");
    const teamIsInactive = isTeamInactive(person.team_id);

    const meta: HTMLElement[] = [];
    if (person.title) meta.push(el("span", { class: "worker-title muted" }, person.title));
    if (person.email) meta.push(el("span", { class: "worker-email muted" }, person.email));

    const actions = canEdit
      ? el(
          "div",
          { class: "form-actions worker-actions" },
          el(
            "button",
            {
              class: "btn btn-quiet",
              type: "button",
              onclick: () => {
                if (editing) closeEdit();
                else startEdit(person);
              },
            },
            editing ? "Close" : "Edit",
          ),
          el(
            "button",
            {
              class: "btn",
              type: "button",
              disabled: busy,
              onclick: () => void toggleActive(person),
            },
            busy ? "Saving…" : isActive ? "Deactivate" : "Activate",
          ),
        )
      : null;

    return el(
      "div",
      {
        class: "card worker-card",
        onclick: (event: MouseEvent) => {
          const target = event.target as Element | null;
          if (target && target.closest("a, button, input, select, textarea, label, form")) return;
          window.location.hash = openHref;
        },
      },
      el(
        "div",
        { class: "worker-card-head" },
        el("h2", { class: "worker-name" }, el("a", { href: openHref }, person.name)),
        !isActive ? el("span", { class: "badge paused-badge" }, "Inactive") : null,
        !hasLogin ? el("span", { class: "badge no-login-badge" }, "No login") : null,
      ),
      meta.length > 0 ? el("div", { class: "worker-meta" }, meta) : null,
      el(
        "div",
        { class: "worker-team" },
        person.team_name
          ? teamIsInactive
            ? el("span", { class: "muted" }, `${person.team_name} (inactive)`)
            : el("span", null, person.team_name)
          : el("span", { class: "muted" }, "No team"),
      ),
      el(
        "div",
        { class: "worker-counts" },
        el(
          "a",
          {
            class: openCount !== null && openCount > 0 ? "worker-count" : "worker-count muted",
            href: openHref,
          },
          `${countText(openCount)} open`,
        ),
        el(
          "a",
          {
            class:
              overdueCount !== null && overdueCount > 0
                ? "worker-count worker-count-overdue"
                : "worker-count muted",
            href: overdueHref,
          },
          `${countText(overdueCount)} overdue`,
        ),
      ),
      actions,
      toggleError[person.id]
        ? el("div", { class: "form-error-slot" }, errorBox(toggleError[person.id]))
        : null,
      editForm(person),
    );
  }

  function renderList(): void {
    clear(listHost);
    if (loading && people.length === 0) {
      listHost.appendChild(el("div", { class: "card loading-card" }, "Loading workers…"));
      return;
    }
    if (loadError) listHost.appendChild(el("div", { class: "card" }, errorBox(loadError)));
    const visible = showInactive ? people : people.filter((p) => p.active !== false);
    if (visible.length === 0) {
      if (loadError) return;
      listHost.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el(
            "p",
            { class: "empty-state" },
            showInactive ? "No people yet." : "No active people.",
          ),
        ),
      );
      return;
    }
    listHost.appendChild(
      el("div", { class: "worker-list" }, visible.map((person) => workerCard(person))),
    );
  }

  function renderAddForm(): void {
    clear(addHost);
    if (!canEdit) return;
    const nameInput = el("input", {
      class: "input",
      id: "add-worker-name",
      type: "text",
      value: newDraft.name,
      maxLength: 100,
      disabled: creating,
      autocomplete: "off",
      placeholder: "Full name",
      oninput: (event: Event) => {
        newDraft.name = (event.target as HTMLInputElement).value;
      },
    });
    const titleInput = el("input", {
      class: "input",
      id: "add-worker-title",
      type: "text",
      value: newDraft.title,
      maxLength: 100,
      disabled: creating,
      placeholder: "Role or job title",
      oninput: (event: Event) => {
        newDraft.title = (event.target as HTMLInputElement).value;
      },
    });
    const emailInput = el("input", {
      class: "input",
      id: "add-worker-email",
      type: "email",
      value: newDraft.email,
      disabled: creating,
      autocomplete: "off",
      placeholder: "name@example.com",
      oninput: (event: Event) => {
        newDraft.email = (event.target as HTMLInputElement).value;
      },
    });
    const teamSelect = el(
      "select",
      {
        class: "select",
        id: "add-worker-team",
        disabled: creating,
        onchange: (event: Event) => {
          newDraft.teamId = (event.target as HTMLSelectElement).value;
        },
      },
      teamOptions(newDraft.teamId),
    );
    addHost.appendChild(
      el(
        "form",
        {
          class: "card form-card",
          novalidate: true,
          onsubmit: (event: Event) => {
            event.preventDefault();
            void createWorker();
          },
        },
        el("h2", null, "Add worker"),
        createError ? el("div", { class: "form-error-slot" }, errorBox(createError)) : null,
        el(
          "div",
          { class: "field-row" },
          el(
            "div",
            { class: "field" },
            el(
              "label",
              { class: "field-label", for: "add-worker-name" },
              "Name ",
              el("span", { class: "req" }, "*"),
            ),
            nameInput,
          ),
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label", for: "add-worker-title" }, "Title"),
            titleInput,
          ),
        ),
        el(
          "div",
          { class: "field-row" },
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label", for: "add-worker-email" }, "Email"),
            emailInput,
          ),
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label", for: "add-worker-team" }, "Team"),
            teamSelect,
          ),
        ),
        el(
          "div",
          { class: "form-actions" },
          el(
            "button",
            { class: "btn btn-primary", type: "submit", disabled: creating },
            creating ? "Adding…" : "Add worker",
          ),
        ),
      ),
    );
  }

  async function createWorker(): Promise<void> {
    if (creating) return;
    const name = newDraft.name.trim();
    if (!name) {
      createError = "Name is required.";
      renderAddForm();
      return;
    }
    creating = true;
    createError = "";
    const payload = {
      name,
      title: newDraft.title.trim() || null,
      email: newDraft.email.trim() || null,
      team_id: newDraft.teamId || null,
    };
    renderAddForm();
    try {
      await api("POST", "/api/admin/people", payload);
      newDraft.name = "";
      newDraft.title = "";
      newDraft.email = "";
      newDraft.teamId = "";
      creating = false;
      renderAddForm();
      await loadPeople();
    } catch (err) {
      creating = false;
      createError = err instanceof Error ? err.message : String(err);
      renderAddForm();
    }
  }

  async function loadPeople(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    renderList();
    try {
      const [data] = await Promise.all([
        api<AdminPerson[] | { people?: AdminPerson[] }>("GET", "/api/admin/people"),
        loadTeams(),
      ]);
      if (id !== requestId) return;
      people = Array.isArray(data) ? data : data && Array.isArray(data.people) ? data.people : [];
    } catch (err) {
      if (id !== requestId) return;
      loadError = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loading = false;
        renderList();
      }
    }
  }

  page.appendChild(listHost);
  if (canEdit) page.appendChild(addHost);
  clear(container);
  container.appendChild(page);
  renderList();
  renderAddForm();
  void loadPeople();
}
