import { api, ApiError } from "../api.js";
import { clear, el } from "../dom.js";
import { setUser } from "../state.js";
import type { AuthUser, LoginResult } from "../types.js";

export function renderLogin(
  container: HTMLElement,
  onLoggedIn?: (user: AuthUser) => void,
): void {
  clear(container);
  let busy = false;
  let error = "";
  let email = "";
  let password = "";

  const errorSlot = el("div", { class: "form-error-slot", role: "alert" });

  const emailInput = el("input", {
    class: "input",
    id: "login-email",
    name: "email",
    type: "email",
    autocomplete: "username",
    required: true,
    placeholder: "you@company.com",
    value: email,
    oninput: (event: Event) => {
      email = (event.target as HTMLInputElement).value;
    },
  });

  const passwordInput = el("input", {
    class: "input",
    id: "login-password",
    name: "password",
    type: "password",
    autocomplete: "current-password",
    required: true,
    value: password,
    oninput: (event: Event) => {
      password = (event.target as HTMLInputElement).value;
    },
  });

  const submitButton = el("button", {
    class: "btn btn-primary",
    type: "submit",
    disabled: busy,
  }, "Sign in");

  function setBusy(next: boolean): void {
    busy = next;
    submitButton.disabled = busy;
    submitButton.textContent = busy ? "Signing in…" : "Sign in";
    emailInput.disabled = busy;
    passwordInput.disabled = busy;
  }

  function showError(message: string): void {
    error = message;
    clear(errorSlot);
    if (error) errorSlot.appendChild(el("div", { class: "inline-message inline-error" }, error));
  }

  async function submit(): Promise<void> {
    if (busy) return;
    error = "";
    showError("");
    setBusy(true);
    try {
      const result = await api<LoginResult>("POST", "/api/auth/login", {
        email: email.trim(),
        password,
      });
      setUser(result.user);
      setBusy(false);
      if (onLoggedIn) {
        onLoggedIn(result.user);
      } else {
        window.location.hash = "#/";
      }
    } catch (err) {
      setBusy(false);
      passwordInput.focus();
      if (err instanceof ApiError) {
        if (err.status === 401) showError("Invalid email or password");
        else if (err.status === 403) showError(err.message || "account disabled");
        else showError(err.message || "Could not sign in");
      } else {
        showError(err instanceof Error ? err.message : String(err));
      }
    }
  }

  const form = el(
    "form",
    {
      class: "login-form",
      novalidate: false,
      onsubmit: (event: Event) => {
        event.preventDefault();
        void submit();
      },
    },
    errorSlot,
    el(
      "div",
      { class: "field" },
      el("label", { class: "label", for: "login-email" }, "Email"),
      emailInput,
    ),
    el(
      "div",
      { class: "field" },
      el("label", { class: "label", for: "login-password" }, "Password"),
      passwordInput,
    ),
    submitButton,
  );

  const page = el(
    "div",
    { class: "login-page" },
    el(
      "div",
      { class: "card login-card" },
      el("h1", null, "Sign in"),
      el("p", { class: "muted" }, "Use your Work Data account to continue."),
      form,
    ),
  );

  container.appendChild(page);
  emailInput.focus();
}
