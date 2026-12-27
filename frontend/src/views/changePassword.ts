import { api, ApiError } from "../api.js";
import { clear, el } from "../dom.js";
import { clearUser } from "../state.js";

export function renderChangePassword(container: HTMLElement): void {
  clear(container);
  let busy = false;

  const errorSlot = el("div", { class: "form-error-slot", role: "alert" });

  const currentInput = el("input", {
    class: "input",
    id: "current-password",
    name: "current-password",
    type: "password",
    autocomplete: "current-password",
    required: true,
  });
  const newInput = el("input", {
    class: "input",
    id: "new-password",
    name: "new-password",
    type: "password",
    autocomplete: "new-password",
    required: true,
    minlength: 8,
    maxlength: 72,
  });
  const confirmInput = el("input", {
    class: "input",
    id: "confirm-password",
    name: "confirm-password",
    type: "password",
    autocomplete: "new-password",
    required: true,
    minlength: 8,
    maxlength: 72,
  });

  const submitButton = el(
    "button",
    { class: "btn btn-primary", type: "submit", disabled: busy },
    "Save password",
  );

  function setBusy(next: boolean): void {
    busy = next;
    submitButton.disabled = busy;
    submitButton.textContent = busy ? "Saving…" : "Save password";
    currentInput.disabled = busy;
    newInput.disabled = busy;
    confirmInput.disabled = busy;
  }

  function showError(message: string): void {
    clear(errorSlot);
    if (message) {
      errorSlot.appendChild(el("div", { class: "inline-message inline-error" }, message));
    }
  }

  function showSuccess(): void {
    const root = document.getElementById("app") ?? container;
    document.title = "Password changed · Work Data";
    clear(root);
    root.appendChild(
      el(
        "div",
        { class: "login-page" },
        el(
          "div",
          { class: "card login-card", role: "status" },
          el("h1", null, "Password changed"),
          el(
            "p",
            { class: "inline-message inline-ok" },
            "Password changed. All sessions were signed out, including this one.",
          ),
          el("p", { class: "muted" }, "Sign in again with your new password."),
          el("a", { class: "btn btn-primary", href: "#/login" }, "Go to sign in"),
        ),
      ),
    );
  }

  async function submit(): Promise<void> {
    if (busy) return;
    showError("");
    const current = currentInput.value;
    const next = newInput.value;
    const confirm = confirmInput.value;
    if (!current) {
      showError("Current password is required.");
      currentInput.focus();
      return;
    }
    if (next.length < 8 || next.length > 72) {
      showError("New password must be 8–72 characters.");
      newInput.focus();
      return;
    }
    if (next !== confirm) {
      showError("New passwords do not match.");
      confirmInput.focus();
      return;
    }
    setBusy(true);
    try {
      await api<{ ok: boolean }>("POST", "/api/auth/change-password", {
        current_password: current,
        new_password: next,
      });
      setBusy(false);
      clearUser();
      showSuccess();
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiError) {
        if (err.status === 401) {
          showError("Your session has expired. Sign in again.");
        } else {
          showError(err.message || "Could not change password");
        }
      } else {
        showError(err instanceof Error ? err.message : String(err));
      }
      currentInput.focus();
    }
  }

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
    el(
      "div",
      { class: "field" },
      el("label", { class: "field-label", for: "current-password" }, "Current password ", el("span", { class: "req" }, "*")),
      currentInput,
    ),
    el(
      "div",
      { class: "field" },
      el("label", { class: "field-label", for: "new-password" }, "New password (8–72 characters) ", el("span", { class: "req" }, "*")),
      newInput,
    ),
    el(
      "div",
      { class: "field" },
      el("label", { class: "field-label", for: "confirm-password" }, "Confirm new password ", el("span", { class: "req" }, "*")),
      confirmInput,
    ),
    el(
      "div",
      { class: "form-actions" },
      submitButton,
      el("a", { class: "btn btn-quiet", href: "#/" }, "Cancel"),
    ),
  );

  container.appendChild(
    el(
      "div",
      { class: "page" },
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Change password"),
        el(
          "p",
          { class: "page-sub" },
          "Changing your password signs out all sessions, including this one.",
        ),
      ),
      form,
    ),
  );
  currentInput.focus();
}
