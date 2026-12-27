import { api } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { plural } from "../format.js";
import { memberScopeHint, state } from "../state.js";

interface AdminTeam {
  id: string;
  name: string;
  active?: boolean;
  lead_id?: string | null;
  lead_name?: string | null;
  member_count?: number | null;
  open_count?: number | null;
  overdue_count?: number | null;
}

interface AdminPerson {
  id: string;
  name: string;
  active?: boolean;
  team_id?: string | null;
  team_name?: string | null;
}

interface EditDraft {
  name: string;
  leadId: string;
  active: boolean;
}

function countValue(team: AdminTeam, key: "open_count" | "overdue_count"): number | null {
  const raw = (team as unknown as Record<string, unknown>)[key];
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

function countText(value: number | null): string {
  return value === null ? "—" : String(value);
}

function memberText(team: AdminTeam): string {
  const raw = (team as unknown as Record<string, unknown>).member_count;
  return typeof raw === "number" && Number.isFinite(raw)
    ? plural(raw, "member")
    : "— members";
}

export function renderTeams(container: HTMLElement): void {
  let teams: AdminTeam[] = [];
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
  const newDraft = { name: "", leadId: "" };

  let editingId: string | null = null;
  let editDraft: EditDraft | null = null;
  let editError = "";
  let savingEdit = false;

  let membersTeamId: string | null = null;
  let memberIds: Set<string> = new Set();
  let membersError = "";
  let savingMembers = false;

  const page = el("div", { class: "page" });
  const scopeHint = memberScopeHint("teams");
  page.appendChild(
    el(
      "header",
      { class: "page-header" },
      el("h1", null, "Teams"),
      el("p", { class: "page-sub" }, "Teams, leads and their work."),
      scopeHint
        ? el("p", { class: "muted small member-scope-hint" }, scopeHint)
        : null,
    ),
  );

  const listHost = el("div", { class: "teams-list-host" });
  const addHost = el("div", { class: "teams-add-host" });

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
        { class: "teams-toolbar" },
        el("label", { class: "check-label" }, checkbox, " Inactive"),
      ),
    );
  }

  function activePeople(): AdminPerson[] {
    return people.filter((person) => person.active !== false);
  }

  function leadOptions(selectedId: string): HTMLElement[] {
    const active = activePeople();
    const options: HTMLElement[] = [
      el("option", { value: "", selected: selectedId === "" }, "No lead"),
    ];
    for (const person of active) {
      options.push(
        el("option", { value: person.id, selected: person.id === selectedId }, person.name),
      );
    }
    if (selectedId && !active.some((person) => person.id === selectedId)) {
      const known = people.find((person) => person.id === selectedId);
      const label = known ? `${known.name} (inactive)` : "Current lead";
      options.push(el("option", { value: selectedId, selected: true }, label));
    }
    return options;
  }

  function startEdit(team: AdminTeam): void {
    if (!canEdit) return;
    editingId = team.id;
    editDraft = {
      name: team.name ?? "",
      leadId: team.lead_id ?? "",
      active: team.active !== false,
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

  async function saveEdit(team: AdminTeam): Promise<void> {
    if (savingEdit || !editDraft) return;
    const draft = editDraft;
    const name = draft.name.trim();
    if (!name) {
      editError = "Team name is required.";
      renderList();
      return;
    }
    savingEdit = true;
    editError = "";
    renderList();
    try {
      await api("PATCH", `/api/admin/teams/${encodeURIComponent(team.id)}`, {
        name,
        lead_id: draft.leadId || null,
        active: draft.active,
      });
      editingId = null;
      editDraft = null;
      editError = "";
      savingEdit = false;
      renderList();
      await loadData();
    } catch (err) {
      savingEdit = false;
      editError = err instanceof Error ? err.message : String(err);
      renderList();
    }
  }

  function toggleMembers(team: AdminTeam): void {
    if (!canEdit) return;
    if (membersTeamId === team.id) {
      closeMembers();
      return;
    }
    membersTeamId = team.id;
    memberIds = new Set(
      activePeople()
        .filter((person) => person.team_id === team.id)
        .map((person) => person.id),
    );
    membersError = "";
    savingMembers = false;
    renderList();
  }

  function closeMembers(): void {
    membersTeamId = null;
    memberIds = new Set();
    membersError = "";
    savingMembers = false;
    renderList();
  }

  async function saveMembers(team: AdminTeam): Promise<void> {
    if (savingMembers || membersTeamId !== team.id) return;
    savingMembers = true;
    membersError = "";
    renderList();
    try {
      await api("PATCH", `/api/admin/teams/${encodeURIComponent(team.id)}`, {
        member_ids: Array.from(memberIds),
      });
      membersTeamId = null;
      memberIds = new Set();
      membersError = "";
      savingMembers = false;
      renderList();
      await loadData();
    } catch (err) {
      savingMembers = false;
      membersError = err instanceof Error ? err.message : String(err);
      renderList();
    }
  }

  function editForm(team: AdminTeam): HTMLElement | null {
    if (!canEdit || editingId !== team.id || !editDraft) return null;
    const draft = editDraft;
    return el(
      "form",
      {
        class: "form-card team-edit",
        novalidate: true,
        onsubmit: (event: Event) => {
          event.preventDefault();
          void saveEdit(team);
        },
      },
      editError ? el("div", { class: "form-error-slot" }, errorBox(editError)) : null,
      el(
        "div",
        { class: "field" },
        el(
          "label",
          { class: "field-label", for: "edit-team-name" },
          "Name ",
          el("span", { class: "req" }, "*"),
        ),
        el("input", {
          class: "input",
          id: "edit-team-name",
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
        el("label", { class: "field-label", for: "edit-team-lead" }, "Lead"),
        el(
          "select",
          {
            class: "select",
            id: "edit-team-lead",
            disabled: savingEdit,
            onchange: (event: Event) => {
              if (editDraft) editDraft.leadId = (event.target as HTMLSelectElement).value;
            },
          },
          leadOptions(draft.leadId),
        ),
      ),
      el(
        "label",
        { class: "check-label" },
        el("input", {
          type: "checkbox",
          id: "edit-team-active",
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

  function membersForm(team: AdminTeam): HTMLElement | null {
    if (!canEdit || membersTeamId !== team.id) return null;
    const active = activePeople();
    return el(
      "form",
      {
        class: "form-card team-members-edit",
        novalidate: true,
        onsubmit: (event: Event) => {
          event.preventDefault();
          void saveMembers(team);
        },
      },
      membersError ? el("div", { class: "form-error-slot" }, errorBox(membersError)) : null,
      el("div", { class: "field-label" }, "Assign members"),
      active.length === 0
        ? el("p", { class: "muted" }, "No active people.")
        : el(
            "div",
            { class: "members-checklist" },
            active.map((person) => {
              const otherTeam =
                person.team_id && person.team_id !== team.id && person.team_name
                  ? ` (${person.team_name})`
                  : "";
              return el(
                "label",
                { class: "check-label" },
                el("input", {
                  type: "checkbox",
                  checked: memberIds.has(person.id),
                  disabled: savingMembers,
                  onchange: (event: Event) => {
                    if ((event.target as HTMLInputElement).checked) memberIds.add(person.id);
                    else memberIds.delete(person.id);
                  },
                }),
                ` ${person.name}${otherTeam}`,
              );
            }),
          ),
      el(
        "div",
        { class: "form-actions" },
        el(
          "button",
          { class: "btn btn-primary", type: "submit", disabled: savingMembers },
          savingMembers ? "Saving…" : "Save members",
        ),
        el(
          "button",
          {
            class: "btn btn-quiet",
            type: "button",
            disabled: savingMembers,
            onclick: closeMembers,
          },
          "Cancel",
        ),
      ),
    );
  }

  function teamCard(team: AdminTeam): HTMLElement {
    const base = `#/work?team_id=${encodeURIComponent(team.id)}`;
    const openHref = `${base}&view=open`;
    const overdueHref = `${base}&view=overdue`;
    const queueHref = `${base}&queue=team`;
    const isActive = team.active !== false;
    const editing = canEdit && editingId === team.id;
    const showingMembers = canEdit && membersTeamId === team.id;
    const openCount = countValue(team, "open_count");
    const overdueCount = countValue(team, "overdue_count");

    const editActions = canEdit
      ? el(
          "div",
          { class: "form-actions team-edit-actions" },
          el(
            "button",
            {
              class: "btn btn-quiet",
              type: "button",
              onclick: () => {
                if (editing) closeEdit();
                else startEdit(team);
              },
            },
            editing ? "Close" : "Edit",
          ),
          el(
            "button",
            {
              class: "btn btn-quiet",
              type: "button",
              onclick: () => toggleMembers(team),
            },
            showingMembers ? "Close members" : "Assign members",
          ),
        )
      : null;

    return el(
      "div",
      {
        class: "card team-card",
        onclick: (event: MouseEvent) => {
          const target = event.target as Element | null;
          if (target && target.closest("a, button, input, select, textarea, label, form")) return;
          window.location.hash = openHref;
        },
      },
      el(
        "div",
        { class: "team-card-head" },
        el("h2", { class: "team-name" }, el("a", { href: openHref }, team.name)),
        !isActive ? el("span", { class: "badge paused-badge" }, "Inactive") : null,
      ),
      el(
        "div",
        { class: "team-lead" },
        team.lead_name
          ? el("span", null, "Lead: ", el("strong", null, team.lead_name))
          : el("span", { class: "muted" }, "No lead — any member can manage"),
      ),
      el("div", { class: "team-members muted" }, memberText(team)),
      el(
        "div",
        { class: "team-counts" },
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
      el(
        "div",
        { class: "team-actions" },
        el("a", { class: "btn team-queue-link", href: queueHref }, "Team queue"),
      ),
      editActions,
      editForm(team),
      membersForm(team),
    );
  }

  function renderList(): void {
    clear(listHost);
    if (loading && teams.length === 0) {
      listHost.appendChild(el("div", { class: "card loading-card" }, "Loading teams…"));
      return;
    }
    if (loadError) listHost.appendChild(el("div", { class: "card" }, errorBox(loadError)));
    const visible = showInactive ? teams : teams.filter((t) => t.active !== false);
    if (visible.length === 0) {
      if (loadError) return;
      listHost.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el(
            "p",
            { class: "empty-state" },
            showInactive ? "No teams yet." : "No active teams.",
          ),
        ),
      );
      return;
    }
    listHost.appendChild(
      el("div", { class: "team-list" }, visible.map((team) => teamCard(team))),
    );
  }

  function renderAddForm(): void {
    clear(addHost);
    if (!canEdit) return;
    const nameInput = el("input", {
      class: "input",
      id: "new-team-name",
      type: "text",
      value: newDraft.name,
      maxLength: 100,
      disabled: creating,
      autocomplete: "off",
      placeholder: "Team name",
      oninput: (event: Event) => {
        newDraft.name = (event.target as HTMLInputElement).value;
      },
    });
    const leadSelect = el(
      "select",
      {
        class: "select",
        id: "new-team-lead",
        disabled: creating,
        onchange: (event: Event) => {
          newDraft.leadId = (event.target as HTMLSelectElement).value;
        },
      },
      leadOptions(newDraft.leadId),
    );
    addHost.appendChild(
      el(
        "form",
        {
          class: "card form-card",
          novalidate: true,
          onsubmit: (event: Event) => {
            event.preventDefault();
            void createTeam();
          },
        },
        el("h2", null, "New team"),
        createError ? el("div", { class: "form-error-slot" }, errorBox(createError)) : null,
        el(
          "div",
          { class: "field-row" },
          el(
            "div",
            { class: "field" },
            el(
              "label",
              { class: "field-label", for: "new-team-name" },
              "Name ",
              el("span", { class: "req" }, "*"),
            ),
            nameInput,
          ),
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label", for: "new-team-lead" }, "Lead"),
            leadSelect,
          ),
        ),
        el(
          "div",
          { class: "form-actions" },
          el(
            "button",
            { class: "btn btn-primary", type: "submit", disabled: creating },
            creating ? "Creating…" : "Create team",
          ),
        ),
      ),
    );
  }

  async function createTeam(): Promise<void> {
    if (creating) return;
    const name = newDraft.name.trim();
    if (!name) {
      createError = "Team name is required.";
      renderAddForm();
      return;
    }
    creating = true;
    createError = "";
    const payload: Record<string, unknown> = { name };
    if (newDraft.leadId) payload.lead_id = newDraft.leadId;
    renderAddForm();
    try {
      await api("POST", "/api/admin/teams", payload);
      newDraft.name = "";
      newDraft.leadId = "";
      creating = false;
      renderAddForm();
      await loadData();
    } catch (err) {
      creating = false;
      createError = err instanceof Error ? err.message : String(err);
      renderAddForm();
    }
  }

  async function loadData(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    renderList();
    try {
      const teamRequest = api<AdminTeam[] | { teams?: AdminTeam[] }>(
        "GET",
        "/api/admin/teams",
      );
      const peopleRequest = canEdit
        ? api<AdminPerson[] | { people?: AdminPerson[] }>("GET", "/api/admin/people")
        : Promise.resolve(null);
      const [teamData, peopleData] = await Promise.all([teamRequest, peopleRequest]);
      if (id !== requestId) return;
      teams = Array.isArray(teamData)
        ? teamData
        : teamData && Array.isArray(teamData.teams)
          ? teamData.teams
          : [];
      if (peopleData) {
        people = Array.isArray(peopleData)
          ? peopleData
          : peopleData && Array.isArray(peopleData.people)
            ? peopleData.people
            : [];
      }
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
  void loadData();
}
