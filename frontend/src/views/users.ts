import { api } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { formatDate } from "../format.js";
import { state } from "../state.js";
import type {
  AuthUser,
  CreateUserResult,
  ResetPasswordResult,
  Role,
  UsersResult,
} from "../types.js";

export function renderUsers(container: HTMLElement): void {
  clear(container);
  const page = el("div", { class: "page" });

  page.appendChild(
    el(
      "header",
      { class: "page-header" },
      el("h1", null, "Users"),
      el("p", { class: "page-sub" }, "Local accounts and roles."),
    ),
  );

  if (state.user?.role !== "admin") {
    page.appendChild(
      el(
        "div",
        { class: "card read-only-card" },
        el("h2", null, "Admin only"),
        el("p", { class: "muted" }, "Only admins can manage local users."),
      ),
    );
    container.appendChild(page);
    return;
  }

  let users: AuthUser[] = [];
  let loading = true;
  let loadError = "";
  let requestId = 0;
  let creating = false;
  let formError = "";
  let generatedPassword = "";
  const drafts = { email: "", name: "", role: "member", personId: "" };
  const busyUsers: Record<string, boolean> = {};
  const userErrors: Record<string, string> = {};
  const userPasswords: Record<string, string> = {};

  function passwordCallout(password: string): HTMLElement {
    const copyButton = el("button", { class: "btn", type: "button" }, "Copy");
    copyButton.addEventListener("click", () => {
      void (async () => {
        try {
          await navigator.clipboard.writeText(password);
          copyButton.textContent = "Copied";
        } catch {
          copyButton.textContent = "Copy failed";
        }
      })();
    });
    return el(
      "div",
      { class: "password-callout", role: "status" },
      el(
        "div",
        { class: "password-callout-head" },
        el("strong", null, "Generated password"),
        el("span", { class: "muted small" }, "Copy it now; it will not be shown again."),
      ),
      el(
        "div",
        { class: "password-callout-row" },
        el("code", { class: "mono password-value" }, password),
        copyButton,
      ),
    );
  }

  function renderUsersList(): HTMLElement {
    const section = el("section", { class: "users-section" });
    if (loading && users.length === 0) {
      section.appendChild(el("div", { class: "card loading-card" }, "Loading users…"));
      return section;
    }
    if (loadError) section.appendChild(el("div", { class: "card" }, errorBox(loadError)));
    if (users.length === 0 && !loadError) {
      section.appendChild(
        el(
          "div",
          { class: "card empty-card" },
          el("p", { class: "empty-state" }, "No users yet. Create one below."),
        ),
      );
      return section;
    }
    section.appendChild(
      el(
        "div",
        { class: "user-list" },
        users.map((user) => {
          const busy = !!busyUsers[user.id];
          const userError = userErrors[user.id];
          const userPassword = userPasswords[user.id];

          const roleSelect = el(
            "select",
            {
              class: "select",
              disabled: busy,
              "aria-label": `Role for ${user.name}`,
              onchange: (event: Event) => {
                void patchUser(user.id, {
                  role: (event.target as HTMLSelectElement).value as Role,
                });
              },
            },
            el("option", { value: "admin", selected: user.role === "admin" }, "admin"),
            el("option", { value: "manager", selected: user.role === "manager" }, "manager"),
            el("option", { value: "member", selected: user.role === "member" }, "member"),
            el("option", { value: "viewer", selected: user.role === "viewer" }, "viewer"),
          );

          const personSelect = el(
            "select",
            {
              class: "select",
              disabled: busy,
              "aria-label": `Linked person for ${user.name}`,
              onchange: (event: Event) => {
                const value = (event.target as HTMLSelectElement).value;
                void patchUser(user.id, { person_id: value || null });
              },
            },
            el("option", { value: "", selected: !user.person_id }, "No person"),
            state.people.map((person) =>
              el(
                "option",
                { value: person.id, selected: person.id === user.person_id },
                person.name,
              ),
            ),
          );

          const activeButton = el(
            "button",
            {
              class: user.active ? "btn btn-warn" : "btn",
              type: "button",
              disabled: busy,
              onclick: () => void patchUser(user.id, { active: !user.active }),
            },
            user.active ? "Disable" : "Enable",
          );

          const resetButton = el(
            "button",
            {
              class: "btn",
              type: "button",
              disabled: busy,
              onclick: () => void resetPassword(user.id),
            },
            busy ? "Working…" : "Reset password",
          );

          return el(
            "article",
            { class: "card user-card" },
            el(
              "div",
              { class: "user-card-head" },
              el("h2", { class: "user-name" }, user.name),
              el("span", { class: `badge role-badge role-${user.role}` }, user.role),
              user.active
                ? el("span", { class: "badge active-badge" }, "Active")
                : el("span", { class: "badge paused-badge" }, "Disabled"),
            ),
            el("p", { class: "user-email muted" }, user.email),
            user.created_at
              ? el(
                  "p",
                  { class: "user-meta muted small" },
                  "Created ",
                  formatDate(user.created_at),
                )
              : null,
            userError
              ? el("div", { class: "form-error-slot" }, errorBox(userError))
              : null,
            userPassword ? passwordCallout(userPassword) : null,
            el(
              "div",
              { class: "user-actions" },
              el(
                "div",
                { class: "field" },
                el("label", { class: "field-label" }, "Role"),
                roleSelect,
              ),
              el(
                "div",
                { class: "field" },
                el("label", { class: "field-label" }, "Linked person"),
                personSelect,
              ),
              el("div", { class: "user-action-buttons" }, activeButton, resetButton),
            ),
          );
        }),
      ),
    );
    return section;
  }

  function renderNewUserForm(): HTMLElement {
    const errorSlot = el("div", { class: "form-error-slot" });
    if (formError) errorSlot.appendChild(errorBox(formError));

    const emailInput = el("input", {
      class: "input",
      type: "email",
      id: "new-user-email",
      required: true,
      value: drafts.email,
      disabled: creating,
      autocomplete: "off",
      oninput: (event: Event) => {
        drafts.email = (event.target as HTMLInputElement).value;
      },
    });
    const nameInput = el("input", {
      class: "input",
      type: "text",
      id: "new-user-name",
      required: true,
      value: drafts.name,
      disabled: creating,
      autocomplete: "off",
      oninput: (event: Event) => {
        drafts.name = (event.target as HTMLInputElement).value;
      },
    });
    const roleSelect = el(
      "select",
      {
        class: "select",
        id: "new-user-role",
        disabled: creating,
        onchange: (event: Event) => {
          drafts.role = (event.target as HTMLSelectElement).value;
        },
      },
      el("option", { value: "admin", selected: drafts.role === "admin" }, "admin"),
      el("option", { value: "manager", selected: drafts.role === "manager" }, "manager"),
      el("option", { value: "member", selected: drafts.role === "member" }, "member"),
      el("option", { value: "viewer", selected: drafts.role === "viewer" }, "viewer"),
    );
    const personSelect = el(
      "select",
      {
        class: "select",
        id: "new-user-person",
        disabled: creating,
        onchange: (event: Event) => {
          drafts.personId = (event.target as HTMLSelectElement).value;
        },
      },
      el("option", { value: "", selected: drafts.personId === "" }, "No person"),
      state.people.map((person) =>
        el(
          "option",
          { value: person.id, selected: person.id === drafts.personId },
          person.name,
        ),
      ),
    );

    const submitButton = el(
      "button",
      { class: "btn btn-primary", type: "submit", disabled: creating },
      creating ? "Creating…" : "Create user",
    );

    return el(
      "form",
      {
        class: "card form-card",
        novalidate: true,
        onsubmit: (event: Event) => {
          event.preventDefault();
          void createUser();
        },
      },
      el("h2", null, "New user"),
      generatedPassword ? passwordCallout(generatedPassword) : null,
      errorSlot,
      el(
        "div",
        { class: "field-row" },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "new-user-email" }, "Email ", el("span", { class: "req" }, "*")),
          emailInput,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "new-user-name" }, "Name ", el("span", { class: "req" }, "*")),
          nameInput,
        ),
      ),
      el(
        "div",
        { class: "field-row" },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "new-user-role" }, "Role"),
          roleSelect,
        ),
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "new-user-person" }, "Linked person"),
          personSelect,
        ),
      ),
      el("div", { class: "form-actions" }, submitButton),
    );
  }

  function render(): void {
    clear(container);
    const view = el("div", { class: "page" });
    view.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Users"),
        el("p", { class: "page-sub" }, "Local accounts and roles."),
      ),
    );
    view.appendChild(renderUsersList());
    view.appendChild(renderNewUserForm());
    container.appendChild(view);
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    render();
    try {
      const data = await api<UsersResult>("GET", "/api/admin/users");
      if (id !== requestId) return;
      users = data.users ?? [];
    } catch (err) {
      if (id !== requestId) return;
      loadError = err instanceof Error ? err.message : String(err);
    }
    if (id !== requestId) return;
    loading = false;
    render();
  }

  async function patchUser(
    userId: string,
    changes: { role?: Role; active?: boolean; person_id?: string | null },
  ): Promise<void> {
    if (busyUsers[userId]) return;
    busyUsers[userId] = true;
    delete userErrors[userId];
    render();
    try {
      const result = await api<{ user: AuthUser }>(
        "PATCH",
        `/api/admin/users/${encodeURIComponent(userId)}`,
        changes,
      );
      users = users.map((entry) =>
        entry.id === result.user.id ? result.user : entry,
      );
      delete busyUsers[userId];
      await load();
    } catch (err) {
      delete busyUsers[userId];
      userErrors[userId] = err instanceof Error ? err.message : String(err);
      render();
    }
  }

  async function resetPassword(userId: string): Promise<void> {
    if (busyUsers[userId]) return;
    busyUsers[userId] = true;
    delete userErrors[userId];
    delete userPasswords[userId];
    render();
    try {
      const result = await api<ResetPasswordResult>(
        "POST",
        `/api/admin/users/${encodeURIComponent(userId)}/reset-password`,
      );
      userPasswords[userId] = result.generated_password;
      delete busyUsers[userId];
      await load();
    } catch (err) {
      delete busyUsers[userId];
      userErrors[userId] = err instanceof Error ? err.message : String(err);
      render();
    }
  }

  async function createUser(): Promise<void> {
    if (creating) return;
    const email = drafts.email.trim();
    const name = drafts.name.trim();
    if (!email || !name) {
      formError = "Email and name are required.";
      render();
      return;
    }
    creating = true;
    formError = "";
    render();
    try {
      const payload: { email: string; name: string; role: Role; person_id?: string } = {
        email,
        name,
        role: drafts.role as Role,
      };
      if (drafts.personId) payload.person_id = drafts.personId;
      const created = await api<CreateUserResult>("POST", "/api/admin/users", payload);
      generatedPassword = created.generated_password ?? "";
      drafts.email = "";
      drafts.name = "";
      drafts.role = "member";
      drafts.personId = "";
      creating = false;
      await load();
    } catch (err) {
      creating = false;
      formError = err instanceof Error ? err.message : String(err);
      render();
    }
  }

  void load();
}
