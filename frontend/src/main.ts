import { api, ApiError, setUnauthorizedHandler } from "./api.js";
import { clear, el } from "./dom.js";
import { clearUser, loadBootstrap, readCachedUser, setUser, state } from "./state.js";
import type { AppNotification, AuthUser } from "./types.js";
import { renderNow } from "./views/now.js";
import { renderWork } from "./views/work.js";
import { renderNewWork } from "./views/newWork.js";
import { renderDetail } from "./views/detail.js";
import { renderSchedule } from "./views/schedule.js";
import { renderTypes } from "./views/types.js";
import { renderLogin } from "./views/login.js";
import { renderUsers } from "./views/users.js";
import { renderWorkers } from "./views/workers.js";
import { renderTeams } from "./views/teams.js";
import { renderAssetLabel, renderAssets } from "./views/assets.js";
import { renderChangePassword } from "./views/changePassword.js";
import { renderAsk } from "./views/ask.js";
import { renderContext } from "./views/context.js";
import { renderNotifications } from "./views/notifications.js";
import { renderNotificationSettings } from "./views/notificationSettings.js";
import { renderAudit } from "./views/audit.js";
import { renderAdminContext } from "./views/adminContext.js";
import { renderConfig } from "./views/config.js";
import {
  currentUserOps,
  flushOfflineQueue,
  isFlushingOfflineQueue,
  loadOfflineQueue,
  subscribeOfflineQueue,
  type OfflineOp,
} from "./offlineQueue.js";

const THEME_KEY = "workdata.theme";
type Theme = "light" | "dark";

function readStoredTheme(): Theme {
  try {
    return window.localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

function currentTheme(): Theme {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

const THEME_COLORS: Record<Theme, string> = { light: "#EDEDED", dark: "#14110E" };

function applyThemeMeta(theme: Theme): void {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", THEME_COLORS[theme]);
}

function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  applyThemeMeta(theme);
  try {
    window.localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Storage unavailable; the theme still applies for this session.
  }
}

const initialTheme = readStoredTheme();
document.documentElement.dataset.theme = initialTheme;
applyThemeMeta(initialTheme);

const app = document.getElementById("app") as HTMLElement;
let viewRoot: HTMLElement | null = null;
let appShellEl: HTMLElement | null = null;
let lastAppRoute = "#/";
let pendingRoute = "";
let unreadCount = 0;
let unreadRequestId = 0;
let offlineBannerEl: HTMLElement | null = null;
let offlineQueuedEl: HTMLElement | null = null;
let queuePanelEl: HTMLElement | null = null;
let queueListEl: HTMLElement | null = null;
let queueCountEl: HTMLElement | null = null;
let queueRetryBtn: HTMLButtonElement | null = null;
let bannerStackEl: HTMLElement | null = null;
let bannerObserver: ResizeObserver | null = null;

const LIST_ORIGIN_KEY = "workdata.listOrigin";
const PENDING_LIST_SCROLL_KEY = "workdata.pendingListScroll";

if ("scrollRestoration" in history) {
  history.scrollRestoration = "manual";
}

let lastListScrollY = 0;
let freshListNavigation = false;

function normalizeHash(hash: string): string {
  return hash === "" ? "#/" : hash;
}

function listRouteKind(hash: string): "now" | "work" | null {
  const raw = normalizeHash(hash).replace(/^#/, "") || "/";
  const path = raw.split("?")[0] || "/";
  if (path === "/") return "now";
  if (path === "/work") return "work";
  return null;
}

function isDetailHash(hash: string): boolean {
  const raw = normalizeHash(hash).replace(/^#/, "") || "/";
  const segments = raw.split("?")[0].split("/").filter((part) => part.length > 0);
  return segments.length === 2 && segments[0] === "work" && segments[1] !== "new";
}

function readSessionJson(key: string): { hash?: unknown; scrollY?: unknown } | null {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed as { hash?: unknown; scrollY?: unknown } : null;
  } catch {
    return null;
  }
}

function writeSessionJson(key: string, value: { hash: string; scrollY: number } | null): void {
  try {
    if (value === null) window.sessionStorage.removeItem(key);
    else window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage unavailable; navigation still works without restored scroll.
  }
}

function trackListNavigation(oldHashRaw: string, newHashRaw: string): void {
  const oldHash = normalizeHash(oldHashRaw);
  const newHash = normalizeHash(newHashRaw);
  const oldList = listRouteKind(oldHash);
  const newList = listRouteKind(newHash);
  const fresh = freshListNavigation;
  freshListNavigation = false;

  if (oldList && isDetailHash(newHash)) {
    const scrollY = Math.max(0, window.scrollY || lastListScrollY);
    writeSessionJson(LIST_ORIGIN_KEY, { hash: oldHash, scrollY });
    writeSessionJson(PENDING_LIST_SCROLL_KEY, null);
    return;
  }
  if (isDetailHash(oldHash) && newList && !fresh) {
    const origin = readSessionJson(LIST_ORIGIN_KEY);
    if (origin && origin.hash === newHash && typeof origin.scrollY === "number") {
      writeSessionJson(PENDING_LIST_SCROLL_KEY, { hash: newHash, scrollY: origin.scrollY });
    }
  }
}

window.addEventListener("scroll", () => {
  if (listRouteKind(window.location.hash)) lastListScrollY = window.scrollY;
}, { passive: true });

document.addEventListener("click", (event) => {
  const target = event.target instanceof Element ? event.target.closest("a.nav-item") : null;
  if (target) freshListNavigation = true;
}, true);

function navItem(
  label: string,
  href: string,
  route: string,
  extraClass = "",
  withBadge = false,
): HTMLAnchorElement {
  const base = extraClass ? `nav-item ${extraClass}` : "nav-item";
  return el(
    "a",
    { class: base, href, dataset: { route } },
    el("span", { class: "nav-item-label" }, label),
    withBadge
      ? el("span", { class: "notif-badge", hidden: true }, "0")
      : null,
  );
}

function navSection(
  label: string,
  items: (HTMLElement | null)[],
  extraClass = "",
): HTMLElement {
  return el(
    "div",
    {
      class: extraClass ? `nav-section ${extraClass}` : "nav-section",
      role: "group",
      "aria-label": label,
    },
    el("div", { class: "nav-label" }, label),
    ...items,
  );
}

function sheetNavSection(
  label: string,
  items: (HTMLElement | null)[],
): HTMLElement {
  return el(
    "div",
    { class: "sheet-nav-section", role: "group", "aria-label": label },
    el("div", { class: "nav-label" }, label),
    ...items,
  );
}

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

const settingsThemeButtons: Array<{ button: HTMLButtonElement; theme: Theme }> = [];

function syncSettingsThemes(): void {
  const active = currentTheme();
  for (const { button, theme } of settingsThemeButtons) {
    button.setAttribute("aria-pressed", theme === active ? "true" : "false");
  }
}

function setTheme(theme: Theme): void {
  applyTheme(theme);
  syncSettingsThemes();
}

let accountTrigger: HTMLElement | null = null;

function closeAccountSheet(sheet: HTMLElement, restoreFocus = true): void {
  if (sheet.hidden) return;
  sheet.hidden = true;
  for (const button of Array.from(
    document.querySelectorAll<HTMLButtonElement>(".account-button"),
  )) {
    button.setAttribute("aria-expanded", "false");
  }
  if (restoreFocus && accountTrigger) accountTrigger.focus();
}

interface TestUser {
  id: string;
  name: string;
  email: string;
  role: string;
  active?: boolean;
}

interface TestingSectionRefs {
  note: HTMLElement;
  list: HTMLElement;
  error: HTMLElement;
}

let testingSections: TestingSectionRefs[] = [];
let testingLoadId = 0;

function testingEnabled(): boolean {
  return Boolean(
    state.user?.is_tester && state.config?.test_mode && !state.user?.impersonating,
  );
}

function testingNoteText(): string {
  const imp = state.user?.impersonating;
  if (imp) {
    return `Currently testing as ${imp.name} (${imp.email}) · ${imp.role}. Switch to another active user below.`;
  }
  return "Not impersonating — signed in as the test account. Switch to any active user below.";
}

function testUserRow(user: TestUser): HTMLElement {
  const imp = state.user?.impersonating;
  const isCurrent = imp?.id === user.id;
  const error = el("p", {
    class: "testing-error inline-message inline-error",
    role: "alert",
    hidden: true,
  });
  const button = el(
    "button",
    { class: "btn testing-switch-btn", type: "button" },
    "Switch",
  );
  button.addEventListener("click", () => {
    void switchTestUser(user, button, error);
  });
  return el(
    "li",
    { class: `testing-user${isCurrent ? " testing-user-current" : ""}` },
    el(
      "div",
      { class: "testing-user-info" },
      el(
        "span",
        { class: "testing-user-name" },
        user.name,
        isCurrent
          ? el("span", { class: "badge testing-current-badge" }, "Current")
          : null,
      ),
      el("span", { class: "testing-user-email muted" }, user.email),
    ),
    el("span", { class: `badge role-badge role-${user.role}` }, user.role),
    button,
    error,
  );
}

async function switchTestUser(
  user: TestUser,
  button: HTMLButtonElement,
  error: HTMLElement,
): Promise<void> {
  button.disabled = true;
  error.hidden = true;
  error.textContent = "";
  button.textContent = "Switching…";
  try {
    await api<{ ok?: boolean }>("POST", "/api/test/switch", { user_id: user.id });
    window.location.reload();
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    if (error.isConnected) {
      error.textContent = `Could not switch to ${user.name}: ${message}`;
      error.hidden = false;
    }
    button.disabled = false;
    button.textContent = "Switch";
  }
}

async function refreshTestingSections(): Promise<void> {
  if (testingSections.length === 0) return;
  const loadId = ++testingLoadId;
  for (const ref of testingSections) {
    ref.note.textContent = testingNoteText();
    ref.error.textContent = "";
    ref.error.hidden = true;
    ref.list.replaceChildren(
      el("li", { class: "testing-status muted" }, "Loading users…"),
    );
  }
  let users: TestUser[];
  try {
    const raw = await api<{ users?: TestUser[] } | TestUser[]>(
      "GET",
      "/api/test/users",
    );
    const list = Array.isArray(raw)
      ? raw
      : raw && Array.isArray(raw.users)
        ? raw.users
        : [];
    users = list.filter((entry) => entry && entry.active !== false);
  } catch (err) {
    if (loadId !== testingLoadId) return;
    const message = err instanceof Error ? err.message : String(err);
    for (const ref of testingSections) {
      ref.list.replaceChildren();
      ref.error.textContent = `Could not load users: ${message}`;
      ref.error.hidden = false;
    }
    return;
  }
  if (loadId !== testingLoadId) return;
  for (const ref of testingSections) {
    ref.note.textContent = testingNoteText();
    ref.list.replaceChildren(
      ...(users.length
        ? users.map((entry) => testUserRow(entry))
        : [el("li", { class: "testing-status muted" }, "No active users found.")]),
    );
  }
}

function makeTestingSection(): HTMLElement {
  const note = el("p", { class: "testing-note muted" }, testingNoteText());
  const list = el("ul", { class: "testing-list" });
  const error = el("p", {
    class: "testing-error inline-message inline-error",
    role: "alert",
    hidden: true,
  });
  testingSections.push({ note, list, error });
  return el(
    "section",
    { class: "settings-card testing-section" },
    el(
      "div",
      { class: "settings-card-head" },
      el("h2", { class: "settings-card-title" }, "Switch user"),
      note,
    ),
    error,
    list,
  );
}

async function returnToTest(
  button: HTMLButtonElement,
  error: HTMLElement,
): Promise<void> {
  button.disabled = true;
  error.hidden = true;
  error.textContent = "";
  button.textContent = "Returning…";
  try {
    await api<{ ok?: boolean }>("POST", "/api/test/return");
    window.location.reload();
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    error.textContent = `Could not return to test account: ${message}`;
    error.hidden = false;
    button.disabled = false;
    button.textContent = "Return to Test";
  }
}

function makeImpersonationBanner(): HTMLElement | null {
  const imp = state.user?.impersonating;
  if (!imp) return null;
  const error = el("span", {
    class: "testing-error impersonation-error",
    role: "alert",
    hidden: true,
  });
  const button = el(
    "button",
    { class: "btn impersonation-return", type: "button" },
    "Return to Test",
  );
  button.addEventListener("click", () => {
    void returnToTest(button, error);
  });
  return el(
    "div",
    {
      class: "impersonation-banner",
      role: "region",
      "aria-label": "Testing session",
    },
    el(
      "span",
      { class: "impersonation-text" },
      "Testing as ",
      el("strong", null, `${imp.name} (${imp.role})`),
      " — ",
    ),
    button,
    error,
  );
}

function applyBannerHeight(): void {
  if (!bannerStackEl) return;
  document.documentElement.style.setProperty(
    "--banner-h",
    `${Math.ceil(bannerStackEl.getBoundingClientRect().height)}px`,
  );
}

function syncBannerOffset(banner: HTMLElement): void {
  bannerStackEl = banner;
  applyBannerHeight();
  if (typeof ResizeObserver !== "undefined") {
    bannerObserver?.disconnect();
    bannerObserver = new ResizeObserver(applyBannerHeight);
    bannerObserver.observe(banner);
  }
}

function makeOfflineBanner(): HTMLElement {
  offlineQueuedEl = el("span", { class: "offline-queue-count", hidden: true });
  const banner = el(
    "div",
    { class: "offline-banner", role: "status", "aria-live": "polite" },
    el("span", { class: "offline-banner-text" }, "Offline — showing last saved data"),
    offlineQueuedEl,
  );
  banner.hidden = navigator.onLine !== false;
  return banner;
}

function syncOfflineBanner(): void {
  if (offlineBannerEl) offlineBannerEl.hidden = navigator.onLine !== false;
  applyBannerHeight();
}

function queueStatusText(op: OfflineOp): string {
  if (op.status === "failed") return op.error ? `Failed: ${op.error}` : "Failed";
  if (op.status === "sending") return "Sending…";
  return "Queued";
}

function makeQueuePanel(): HTMLElement {
  queueCountEl = el("span", { class: "queue-count" }, "0");
  queueListEl = el("ul", { class: "queue-list" });
  queueRetryBtn = el(
    "button",
    {
      class: "btn btn-quiet queue-retry",
      type: "button",
      onclick: () => {
        void retryQueuedActions();
      },
    },
    "Retry",
  );
  const panel = el(
    "div",
    { class: "queue-panel", role: "region", "aria-label": "Queued actions and photos", hidden: true },
    el(
      "div",
      { class: "queue-panel-head" },
      el("span", { class: "queue-title" }, "Queued (", queueCountEl, ")"),
      queueRetryBtn,
    ),
    queueListEl,
  );
  queuePanelEl = panel;
  return panel;
}

function updateQueueUI(): void {
  const ops = currentUserOps();
  const count = ops.length;
  const photoCount = ops.filter((op) => op.type === "photo").length;
  if (offlineQueuedEl) {
    offlineQueuedEl.hidden = count === 0;
    const photoNote =
      photoCount > 0
        ? ` (${photoCount} photo${photoCount === 1 ? "" : "s"})`
        : "";
    offlineQueuedEl.textContent =
      count > 0
        ? ` · ${count} queued ${count === 1 ? "action" : "actions"}${photoNote}`
        : "";
  }
  if (queuePanelEl && queueListEl && queueCountEl && queueRetryBtn) {
    queuePanelEl.hidden = count === 0;
    queueCountEl.textContent = String(count);
    queueListEl.replaceChildren(
      ...ops.map((op) =>
        el(
          "li",
          { class: `queue-row queue-row-${op.status}` },
          el(
            "a",
            { class: "queue-item-link", href: `#/work/${encodeURIComponent(op.item_id)}` },
            op.label,
          ),
          el("span", { class: `queue-status queue-status-${op.status}` }, queueStatusText(op)),
        ),
      ),
    );
    const offline = navigator.onLine === false;
    const flushingNow = isFlushingOfflineQueue();
    queueRetryBtn.disabled = offline || flushingNow || count === 0;
    queueRetryBtn.textContent = flushingNow ? "Retrying…" : "Retry";
    queueRetryBtn.title = offline ? "Reconnect to retry queued actions and photos" : "";
  }
  applyBannerHeight();
}

async function flushQueuedActions(retryFailed = false): Promise<void> {
  if (navigator.onLine === false) {
    updateQueueUI();
    return;
  }
  await flushOfflineQueue({ retryFailed });
  updateQueueUI();
}

async function retryQueuedActions(): Promise<void> {
  if (navigator.onLine === false || isFlushingOfflineQueue()) return;
  updateQueueUI();
  await flushQueuedActions(true);
}

async function clearOfflineApiCache(): Promise<void> {
  if (!("caches" in window)) return;
  try {
    const keys = await caches.keys();
    await Promise.all(
      keys
        .filter((key) => key.startsWith("workdata-api-"))
        .map((key) => caches.delete(key)),
    );
  } catch {
    // Cache cleanup is best-effort.
  }
}

type SettingsSection =
  | "appearance"
  | "account"
  | "notifications"
  | "ai"
  | "testing"
  | "about";

const SETTINGS_TITLES: Record<SettingsSection, string> = {
  appearance: "Appearance",
  account: "Account",
  notifications: "Notifications",
  ai: "AI",
  testing: "Testing",
  about: "About",
};

const APP_VERSION = "0.1.0";

function settingsPageHead(title: string, subtitle?: string): HTMLElement {
  return el(
    "header",
    { class: "settings-page-head" },
    el("h1", { id: "settings-section-title", class: "settings-page-title" }, title),
    subtitle ? el("p", { class: "settings-page-sub muted" }, subtitle) : null,
  );
}

function settingsCard(
  title: string | null,
  description: string | null,
  ...children: (HTMLElement | null)[]
): HTMLElement {
  const head =
    title || description
      ? el(
          "div",
          { class: "settings-card-head" },
          title ? el("h2", { class: "settings-card-title" }, title) : null,
          description ? el("p", { class: "settings-row-help" }, description) : null,
        )
      : null;
  return el("section", { class: "settings-card" }, head, ...children);
}

function settingsRow(
  label: string,
  description: string | null,
  control: HTMLElement | null,
  opts: { forId?: string; className?: string } = {},
): HTMLElement {
  const labelEl = opts.forId
    ? el("label", { class: "settings-row-label", for: opts.forId }, label)
    : el("span", { class: "settings-row-label" }, label);
  return el(
    "div",
    { class: `settings-row${opts.className ? ` ${opts.className}` : ""}` },
    el(
      "div",
      { class: "settings-row-info" },
      labelEl,
      description ? el("p", { class: "settings-row-help" }, description) : null,
    ),
    el("div", { class: "settings-row-control" }, control),
  );
}

function renderSettingsPage(requested: string | undefined): void {
  if (!viewRoot || !state.user) return;
  const user = state.user;
  const company = state.config?.company ?? "Work Data";
  let active: SettingsSection = "account";
  if (requested === "appearance" || requested === "about") active = requested;
  else if (requested === "notifications" && user.role === "admin") {
    active = "notifications";
  } else if (requested === "ai" && user.role === "admin") {
    active = "ai";
  } else if (requested === "testing" && testingEnabled()) active = "testing";
  else if (requested === "account") active = "account";

  settingsThemeButtons.length = 0;
  testingSections = [];
  testingLoadId += 1;

  const sections: SettingsSection[] = [
    "appearance",
    "account",
    ...(user.role === "admin"
      ? (["notifications", "ai"] as SettingsSection[])
      : []),
    ...(testingEnabled() ? (["testing"] as SettingsSection[]) : []),
    "about",
  ];

  const nav = el(
    "nav",
    { class: "settings-nav", "aria-label": "Settings sections" },
    sections.map((section) =>
      el(
        "a",
        {
          class: `settings-nav-item${section === active ? " active" : ""}`,
          href: `#/settings/${section}`,
          "aria-current": section === active ? "page" : null,
        },
        SETTINGS_TITLES[section],
      ),
    ),
  );

  let content: HTMLElement;
  if (active === "appearance") {
    const themeOptions = el(
      "div",
      { class: "theme-options", role: "group", "aria-label": "Theme" },
      (["light", "dark"] as Theme[]).map((theme) => {
        const button = el(
          "button",
          { class: "theme-option", type: "button", "aria-pressed": "false" },
          theme === "light" ? "Light" : "Dark",
        );
        button.addEventListener("click", () => setTheme(theme));
        settingsThemeButtons.push({ button, theme });
        return button;
      }),
    );
    syncSettingsThemes();
    content = el(
      "div",
      { class: "settings-content", role: "region", "aria-labelledby": "settings-section-title" },
      settingsPageHead("Appearance", "Choose how Work Data looks on this device."),
      settingsCard(
        "Display",
        null,
        settingsRow(
          "Theme",
          "Choose Light or Dark. Saved on this device.",
          themeOptions,
        ),
      ),
    );
  } else if (active === "account") {
    const nameError = el("p", {
      class: "settings-row-error inline-message inline-error",
      role: "alert",
      hidden: true,
    });
    const nameInput = el("input", {
      class: "input settings-input",
      id: "settings-name",
      name: "name",
      type: "text",
      value: user.name,
      maxLength: 100,
      autocomplete: "name",
      required: true,
    });
    const saveNameBtn = el(
      "button",
      { class: "btn btn-primary settings-save-btn", type: "submit" },
      "Save",
    );
    let nameSaving = false;
    const syncNameButton = (): void => {
      const trimmed = nameInput.value.trim();
      saveNameBtn.disabled =
        nameSaving || trimmed.length === 0 || trimmed === (state.user?.name ?? "");
    };
    const saveName = async (): Promise<void> => {
      if (nameSaving) return;
      const trimmed = nameInput.value.trim();
      if (!trimmed) {
        nameError.textContent = "Name is required.";
        nameError.hidden = false;
        nameInput.focus();
        return;
      }
      if (trimmed.length > 100) {
        nameError.textContent = "Name must be 100 characters or fewer.";
        nameError.hidden = false;
        nameInput.focus();
        return;
      }
      nameSaving = true;
      saveNameBtn.disabled = true;
      saveNameBtn.textContent = "Saving…";
      nameError.hidden = true;
      nameError.textContent = "";
      try {
        const result = await api<Partial<AuthUser> & { user?: AuthUser }>(
          "PATCH",
          "/api/auth/me",
          { name: trimmed },
        );
        const updated = (result?.user ?? result ?? {}) as Partial<AuthUser>;
        const savedName =
          typeof updated.name === "string" && updated.name.trim()
            ? updated.name.trim()
            : trimmed;
        if (state.user) {
          setUser({ ...state.user, ...updated, name: savedName });
        }
        buildShell();
        renderSettingsPage("account");
      } catch (err) {
        nameSaving = false;
        saveNameBtn.textContent = "Save";
        nameError.textContent = err instanceof Error && err.message ? err.message : String(err);
        nameError.hidden = false;
        if (nameError.isConnected) syncNameButton();
      }
    };
    const nameForm = el(
      "form",
      {
        class: "settings-inline-form",
        noValidate: true,
        onsubmit: (event: Event) => {
          event.preventDefault();
          void saveName();
        },
      },
      nameInput,
      saveNameBtn,
    );
    nameInput.addEventListener("input", () => {
      nameError.hidden = true;
      nameError.textContent = "";
      syncNameButton();
    });
    syncNameButton();
    const emailInput = el("input", {
      class: "input settings-input",
      id: "settings-email",
      name: "email",
      type: "email",
      value: user.email,
      readonly: true,
      "aria-readonly": "true",
    });
    content = el(
      "div",
      { class: "settings-content", role: "region", "aria-labelledby": "settings-section-title" },
      settingsPageHead("Account", "Manage your profile and password."),
      settingsCard(
        "Profile",
        null,
        settingsRow(
          "Name",
          "Shown next to your work activity and history.",
          el("div", { class: "settings-control-stack" }, nameForm, nameError),
          { forId: "settings-name" },
        ),
        settingsRow("Email", "Used to sign in.", emailInput, {
          forId: "settings-email",
        }),
        settingsRow(
          "Role",
          "Your permissions in Work Data.",
          el(
            "span",
            { class: "settings-value" },
            el(
              "span",
              { class: `badge role-badge role-${user.role} settings-role-badge` },
              user.role,
            ),
          ),
        ),
      ),
      settingsCard(
        "Password",
        null,
        settingsRow(
          "Change password",
          "Update the password used to sign in.",
          el(
            "a",
            { class: "btn settings-row-action", href: "#/change-password" },
            "Change password",
          ),
        ),
      ),
    );
  } else if (active === "notifications") {
    const notificationsHost = el("div", { class: "notif-settings-host" });
    content = el(
      "div",
      { class: "settings-content", role: "region", "aria-labelledby": "settings-section-title" },
      settingsPageHead(
        "Notifications",
        "Admin settings for digest escalations and outbound webhook. Applies to the next digest run.",
      ),
      el("section", { class: "settings-card settings-card-notif" }, notificationsHost),
    );
    renderNotificationSettings(notificationsHost);
  } else if (active === "ai") {
    const aiOn = Boolean(state.config?.ask_enabled);
    const sttOn = Boolean(state.config?.stt_enabled);
    const statusBadge = (on: boolean, onText = "Configured", offText = "Not configured") =>
      el(
        "span",
        { class: `badge ${on ? "active-badge" : "paused-badge"}` },
        on ? onText : offText,
      );
    content = el(
      "div",
      { class: "settings-content", role: "region", "aria-labelledby": "settings-section-title" },
      settingsPageHead(
        "AI",
        "Read-only status of local AI and speech-to-text for this installation.",
      ),
      settingsCard(
        "Status",
        "Server-side configuration; change it in the config file or environment, then restart the app.",
        settingsRow(
          "Local AI model",
          aiOn
            ? "Ask answers questions and AI split suggestions are available."
            : "Not configured — Ask opens in preview mode with example answers.",
          statusBadge(aiOn, "Configured", "Not configured (preview mode)"),
        ),
        settingsRow(
          "Speech to text (STT)",
          sttOn
            ? "Voice questions can be recorded and transcribed in Ask."
            : "Not configured — the Mic button is hidden in Ask.",
          statusBadge(sttOn),
        ),
      ),
      settingsCard(
        "How to configure",
        null,
        el(
          "div",
          { class: "settings-ai-help" },
          el(
            "p",
            { class: "muted small" },
            "Set the ai and stt blocks in the company config (config/default.json or the company override) or use server environment variables. Keys are env-only and never shown here.",
          ),
          el(
            "p",
            { class: "muted small" },
            "Local AI: provider=local, model and a loopback or private-LAN base_url; env WD_AI_PROVIDER, WD_AI_MODEL, WD_AI_BASE_URL, WD_AI_API_KEY.",
          ),
          el(
            "p",
            { class: "muted small" },
            "Speech to text: same fields; env WD_STT_PROVIDER, WD_STT_MODEL, WD_STT_BASE_URL, WD_STT_API_KEY. Restart the app after changes.",
          ),
        ),
      ),
    );
  } else if (active === "testing") {
    content = el(
      "div",
      { class: "settings-content", role: "region", "aria-labelledby": "settings-section-title" },
      settingsPageHead(
        "Testing",
        "Switch to another active user to see Work Data as they do.",
      ),
      makeTestingSection(),
    );
    void refreshTestingSections();
  } else {
    content = el(
      "div",
      { class: "settings-content", role: "region", "aria-labelledby": "settings-section-title" },
      settingsPageHead("About"),
      settingsCard(
        "Application",
        null,
        settingsRow("Company", null, el("span", { class: "settings-value" }, company)),
        settingsRow("App", null, el("span", { class: "settings-value" }, "Work Data")),
        settingsRow("Version", null, el("span", { class: "settings-value" }, APP_VERSION)),
      ),
    );
  }

  const exitHref =
    lastAppRoute && !lastAppRoute.startsWith("#/settings") ? lastAppRoute : "#/";
  const sidebarCol = el(
    "aside",
    { class: "settings-sidebar-col" },
    el(
      "a",
      { class: "settings-brand", href: exitHref, "aria-label": "Back to Work Data" },
      el("span", { class: "settings-brand-name" }, "← Work Data"),
      el("span", { class: "settings-brand-company" }, company),
    ),
    el("div", { class: "nav-label settings-nav-label" }, "SETTINGS"),
    nav,
  );
  const settingsShell = el(
    "div",
    { class: "settings-shell" },
    sidebarCol,
    el("main", { class: "settings-main" }, content),
  );
  clear(viewRoot);
  viewRoot.appendChild(settingsShell);
  appShellEl?.classList.add("settings-mode");
  document.title = `${SETTINGS_TITLES[active]} · Settings · Work Data`;
}

function buildShell(): void {
  const user = state.user;
  if (!user) return;
  const company = state.config?.company ?? "Work Data";
  testingSections = [];
  testingLoadId += 1;
  bannerObserver?.disconnect();
  bannerObserver = null;
  bannerStackEl = null;
  offlineBannerEl = null;
  offlineQueuedEl = null;
  queuePanelEl = null;
  queueListEl = null;
  queueCountEl = null;
  queueRetryBtn = null;
  document.documentElement.style.removeProperty("--banner-h");

  const sidebar = el(
    "aside",
    { class: "sidebar" },
    el(
      "div",
      { class: "brand" },
      el("div", { class: "brand-name" }, "Work Data"),
      el("div", { class: "brand-company" }, company),
    ),
    el(
      "nav",
      { class: "nav nav-work", "aria-label": "Main navigation" },
      navSection("AI", [navItem("Ask", "#/ask", "ask")]),
      navSection("WORK", [
        navItem("Now", "#/", "now"),
        navItem("All work", "#/work", "work"),
      ]),
      navSection("PEOPLE", [
        navItem("Workers", "#/workers", "workers"),
        navItem("Teams", "#/teams", "teams"),
      ]),
      navSection("OPERATIONS", [
        navItem("Schedule", "#/schedule", "schedule"),
        navItem("Notifications", "#/notifications", "notifications", "", true),
        navItem("Assets", "#/assets", "assets"),
      ]),
      user.role === "admin" || user.role === "manager"
        ? navSection(
            "ADMIN",
            [
              navItem("Work types", "#/types", "types"),
              user.role === "admin"
                ? navItem("Users", "#/admin/users", "users")
                : null,
              user.role === "admin"
                ? navItem("Audit log", "#/admin/audit", "audit")
                : null,
              user.role === "admin"
                ? navItem("Context", "#/admin/context", "admin-context")
                : null,
              user.role === "admin"
                ? navItem("Config", "#/admin/config", "config")
                : null,
            ],
            "nav-admin",
          )
        : null,
    ),
  );

  const accountName = user.name;

  function makeAccountButton(
    extraClass: string,
    label: string,
    withBadge = false,
  ): HTMLButtonElement {
    return el(
      "button",
      {
        class: `btn account-button ${extraClass}`,
        type: "button",
        "aria-haspopup": "dialog",
        "aria-expanded": "false",
        "aria-label": `Account: ${accountName}`,
        title: accountName,
      },
      label,
      withBadge
        ? el("span", { class: "notif-badge phone-account-badge", hidden: true }, "0")
        : null,
    );
  }

  const accountButton = makeAccountButton("phone-account-button", initials(user.name), true);
  const desktopAccountButton = makeAccountButton("desktop-account-button", user.name);

  const canAdd = user.role === "member" || user.role === "admin" || user.role === "manager";
  const phoneHeader = el(
    "header",
    { class: "phone-header" },
    el(
      "div",
      { class: "phone-brand" },
      el("span", { class: "brand-name" }, "Work Data"),
      el("span", { class: "brand-company" }, company),
    ),
    el(
      "div",
      { class: "phone-header-actions" },
      canAdd
        ? el("a", { class: "btn btn-primary phone-add", href: "#/work/new" }, "+ New")
        : null,
      el("a", { class: "btn btn-ghost phone-ask", href: "#/ask" }, "Ask"),
      accountButton,
    ),
  );

  const desktopTopbar = el(
    "header",
    { class: "desktop-topbar" },
    el(
      "div",
      { class: "desktop-topbar-actions" },
      canAdd
        ? el("a", { class: "btn btn-primary desktop-add", href: "#/work/new" }, "+ New")
        : null,
      desktopAccountButton,
    ),
  );

  const phoneTabbar = el(
    "nav",
    { class: "phone-tabbar", "aria-label": "Main navigation" },
    navItem("Now", "#/", "now", "phone-tab"),
    navItem("All work", "#/work", "work", "phone-tab"),
    navItem("Schedule", "#/schedule", "schedule", "phone-tab"),
    user.role === "admin" || user.role === "manager"
      ? navItem("Types", "#/types", "types", "phone-tab")
      : null,
  );

  const sheetClose = el(
    "button",
    { class: "btn btn-ghost sheet-close", type: "button", "aria-label": "Close account menu" },
    "Close",
  );
  const sheetSignOutButton = el(
    "button",
    { class: "btn btn-ghost user-signout sheet-signout", type: "button" },
    "Sign out",
  );
  sheetSignOutButton.addEventListener("click", () => {
    void signOut(sheetSignOutButton);
  });
  const sheetPanel = el(
    "div",
    {
      class: "account-sheet-panel",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "Account",
      tabIndex: -1,
    },
    el(
      "div",
      { class: "account-sheet-head" },
      el(
        "div",
        { class: "account-sheet-title-row" },
        el("div", { class: "nav-label" }, "SIGNED IN"),
        sheetClose,
      ),
      el(
        "div",
        { class: "user-identity" },
        el("span", { class: "user-name" }, user.name),
        el("span", { class: `badge role-badge role-${user.role}` }, user.role),
      ),
    ),
    el(
      "nav",
      { class: "user-menu", "aria-label": "Account" },
      el("a", { class: "user-menu-link user-menu-button", href: "#/settings" }, "Settings"),
      sheetSignOutButton,
      el(
        "div",
        { class: "sheet-phone-nav" },
        sheetNavSection("AI", [
          el("a", { class: "user-menu-link user-menu-sheet-ask", href: "#/ask" }, "Ask"),
        ]),
        sheetNavSection("PEOPLE", [
          el("a", { class: "user-menu-link", href: "#/workers" }, "Workers"),
          el("a", { class: "user-menu-link", href: "#/teams" }, "Teams"),
        ]),
        sheetNavSection("OPERATIONS", [
          el(
            "a",
            { class: "user-menu-link user-menu-notifications", href: "#/notifications" },
            el("span", null, "Notifications"),
            el("span", { class: "notif-badge", hidden: true }, "0"),
          ),
          el("a", { class: "user-menu-link", href: "#/assets" }, "Assets"),
        ]),
        user.role === "admin"
          ? sheetNavSection("ADMIN", [
              el("a", { class: "user-menu-link", href: "#/admin/users" }, "Users"),
              el("a", { class: "user-menu-link", href: "#/admin/audit" }, "Audit log"),
              el("a", { class: "user-menu-link", href: "#/admin/context" }, "Context"),
              el("a", { class: "user-menu-link", href: "#/admin/config" }, "Config"),
            ])
          : null,
      ),
    ),
  );

  const backdrop = el("div", { class: "account-sheet-backdrop" });
  const sheet = el(
    "div",
    { class: "account-sheet", hidden: true },
    backdrop,
    sheetPanel,
  );
  sheetClose.addEventListener("click", () => closeAccountSheet(sheet));
  backdrop.addEventListener("click", () => closeAccountSheet(sheet));
  sheet.addEventListener("click", (event) => {
    const target = event.target as Element | null;
    if (target && target.closest("a")) closeAccountSheet(sheet, false);
  });
  for (const button of [accountButton, desktopAccountButton]) {
    button.addEventListener("click", () => {
      accountTrigger = button;
      sheet.hidden = false;
      button.setAttribute("aria-expanded", "true");
      sheetPanel.focus();
    });
  }

  viewRoot = el("main", { class: "content", id: "view" });
  const mainColumn = el("div", { class: "main-column" }, desktopTopbar, viewRoot);
  const banner = makeImpersonationBanner();
  offlineBannerEl = makeOfflineBanner();
  const queuePanel = makeQueuePanel();
  const bannerStack = el(
    "div",
    { class: "banner-stack" },
    banner,
    offlineBannerEl,
    queuePanel,
  );
  const shell = el(
    "div",
    { class: "app-shell" },
    bannerStack,
    sidebar,
    phoneHeader,
    mainColumn,
    phoneTabbar,
    sheet,
  );
  clear(app);
  app.appendChild(shell);
  appShellEl = shell;
  syncBannerOffset(bannerStack);
  updateQueueUI();
  syncUnreadBadges();
}

async function signOut(button: HTMLButtonElement): Promise<void> {
  button.disabled = true;
  button.textContent = "Signing out…";
  try {
    await api<{ ok: boolean }>("POST", "/api/auth/logout");
  } catch {
    // Local sign-out regardless of server response.
  }
  await clearOfflineApiCache();
  clearUser();
  pendingRoute = "";
  enterLogin();
}

function syncUnreadBadges(): void {
  const count = Math.max(0, unreadCount);
  const text = count > 99 ? "99+" : String(count);
  for (const badge of Array.from(document.querySelectorAll<HTMLElement>(".notif-badge"))) {
    badge.textContent = text;
    badge.hidden = count === 0;
    badge.setAttribute(
      "aria-label",
      count === 0 ? "" : `${count} unread notification${count === 1 ? "" : "s"}`,
    );
    badge.title = count > 0 ? `${count} unread` : "";
  }
}

function setUnreadCount(count: number): void {
  unreadCount = Number.isFinite(count) ? Math.max(0, Math.trunc(count)) : 0;
  syncUnreadBadges();
}

async function refreshUnreadCount(): Promise<void> {
  if (!state.user) return;
  const id = ++unreadRequestId;
  try {
    const data = await api<{ notifications?: AppNotification[]; unread_count?: number }>(
      "GET",
      "/api/notifications",
    );
    if (id !== unreadRequestId || !state.user) return;
    let count: number;
    if (typeof data?.unread_count === "number") count = data.unread_count;
    else if (Array.isArray(data?.notifications)) {
      count = data.notifications.filter((entry) => !entry.read_at).length;
    } else count = unreadCount;
    setUnreadCount(count);
  } catch {
    // Badge keeps its last known count; the inbox shows load errors inline.
  }
}

function setActiveNav(route: string): void {
  for (const link of Array.from(document.querySelectorAll<HTMLAnchorElement>(".nav-item"))) {
    const active = link.dataset.route === route;
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}

function renderNotFound(): void {
  if (!viewRoot) return;
  clear(viewRoot);
  viewRoot.appendChild(
    el(
      "div",
      { class: "page" },
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Page not found"),
      ),
      el(
        "div",
        { class: "card" },
        el("p", { class: "muted" }, "That page does not exist in Work Data."),
        el("a", { class: "btn btn-primary", href: "#/" }, "Go to Now"),
      ),
    ),
  );
}

async function handleLoggedIn(user: AuthUser): Promise<void> {
  setUser(user);
  await clearOfflineApiCache();
  await loadBootstrap();
  if (state.loadError) {
    clear(app);
    showBootError(state.loadError);
    return;
  }
  await loadOfflineQueue();
  buildShell();
  const target = pendingRoute || "#/";
  pendingRoute = "";
  if (window.location.hash === target) {
    renderRoute();
  } else {
    window.location.hash = target;
  }
  void flushQueuedActions(false);
}

function enterLogin(): void {
  unreadRequestId += 1;
  setUnreadCount(0);
  if (window.location.hash && !window.location.hash.startsWith("#/login")) {
    pendingRoute = window.location.hash;
  }
  if (window.location.hash !== "#/login") {
    history.replaceState(null, "", "#/login");
  }
  viewRoot = null;
  clear(app);
  renderLogin(app, (user) => {
    void handleLoggedIn(user);
  });
}

function renderRoute(): void {
  const raw = window.location.hash.replace(/^#/, "") || "/";
  const path = raw.split("?")[0] || "/";
  const segments = path.split("/").filter((part) => part.length > 0);

  if (!state.user) {
    if (!(segments.length === 1 && segments[0] === "login")) {
      if (window.location.hash && !window.location.hash.startsWith("#/login")) {
        pendingRoute = window.location.hash;
      }
      history.replaceState(null, "", "#/login");
    }
    viewRoot = null;
    clear(app);
    renderLogin(app, (user) => {
      void handleLoggedIn(user);
    });
    return;
  }

  if (segments.length === 1 && segments[0] === "login") {
    window.location.hash = "#/";
    return;
  }

  if (!viewRoot) return;
  const first = segments[0];
  if (!(first === "notifications" && segments.length === 1)) {
    void refreshUnreadCount();
  }
  const isSettingsRoute = first === "settings" && segments.length <= 2;
  if (isSettingsRoute) {
    appShellEl?.classList.add("settings-mode");
  } else {
    appShellEl?.classList.remove("settings-mode");
    const currentHash = window.location.hash || "#/";
    if (!currentHash.startsWith("#/settings")) lastAppRoute = currentHash;
  }
  document.title = "Work Data";

  if (segments.length === 0) {
    setActiveNav("now");
    document.title = "Now · Work Data";
    renderNow(viewRoot);
    return;
  }
  if (first === "work") {
    setActiveNav("work");
    if (segments.length === 1) {
      document.title = "All work · Work Data";
      renderWork(viewRoot);
    } else if (segments[1] === "new" && segments.length === 2) {
      document.title = "New work · Work Data";
      renderNewWork(viewRoot);
    } else if (segments.length === 2) {
      document.title = "Work item · Work Data";
      renderDetail(viewRoot, decodeURIComponent(segments[1]));
    } else {
      renderNotFound();
    }
  } else if (first === "schedule" && segments.length === 1) {
    setActiveNav("schedule");
    document.title = "Schedule · Work Data";
    renderSchedule(viewRoot);
  } else if (first === "notifications" && segments.length === 1) {
    setActiveNav("notifications");
    document.title = "Notifications · Work Data";
    renderNotifications(viewRoot, (count) => setUnreadCount(count));
  } else if (first === "workers" && segments.length === 1) {
    setActiveNav("workers");
    document.title = "Workers · Work Data";
    renderWorkers(viewRoot);
  } else if (first === "teams" && segments.length === 1) {
    setActiveNav("teams");
    document.title = "Teams · Work Data";
    renderTeams(viewRoot);
  } else if (first === "assets" && segments.length === 1) {
    setActiveNav("assets");
    document.title = "Assets · Work Data";
    renderAssets(viewRoot);
  } else if (
    first === "assets" &&
    segments.length === 3 &&
    segments[2] === "label"
  ) {
    setActiveNav("assets");
    document.title = "QR label · Work Data";
    renderAssetLabel(viewRoot, decodeURIComponent(segments[1]));
  } else if (first === "types" && segments.length === 1) {
    setActiveNav("types");
    document.title = "Types · Work Data";
    renderTypes(viewRoot);
  } else if (
    first === "admin" &&
    segments.length === 2 &&
    segments[1] === "users"
  ) {
    setActiveNav("users");
    document.title = "Users · Work Data";
    renderUsers(viewRoot);
  } else if (
    first === "admin" &&
    segments.length === 2 &&
    segments[1] === "audit"
  ) {
    setActiveNav("audit");
    document.title = "Audit log · Work Data";
    renderAudit(viewRoot);
  } else if (
    first === "admin" &&
    segments.length === 2 &&
    segments[1] === "context"
  ) {
    setActiveNav("admin-context");
    document.title = "Imported context · Work Data";
    renderAdminContext(viewRoot);
  } else if (
    first === "admin" &&
    segments.length === 2 &&
    segments[1] === "config"
  ) {
    setActiveNav("config");
    document.title = "Config export/import · Work Data";
    renderConfig(viewRoot);
  } else if (first === "ask" && segments.length === 1) {
    setActiveNav("ask");
    document.title = "Ask · Work Data";
    renderAsk(viewRoot);
  } else if (first === "context" && segments.length === 2) {
    setActiveNav("");
    document.title = "Context · Work Data";
    renderContext(viewRoot, decodeURIComponent(segments[1]));
  } else if (first === "settings" && segments.length <= 2) {
    setActiveNav("");
    renderSettingsPage(segments[1]);
  } else if (first === "change-password" && segments.length === 1) {
    setActiveNav("");
    document.title = "Change password · Work Data";
    renderChangePassword(viewRoot);
  } else {
    setActiveNav("");
    renderNotFound();
  }
  window.scrollTo(0, 0);
}

function showBootError(message: string): void {
  clear(app);
  app.appendChild(
    el(
      "div",
      { class: "boot-error" },
      el("div", { class: "card" },
        el("h1", null, "Could not load Work Data"),
        el("p", { class: "inline-message inline-error" }, message),
        el("button", { class: "btn btn-primary", type: "button", onclick: () => window.location.reload() }, "Retry"),
      ),
    ),
  );
}

async function boot(): Promise<void> {
  clear(app);
  app.appendChild(el("div", { class: "boot-loading" }, "Loading Work Data…"));
  let user: AuthUser | null = null;
  try {
    user = await api<AuthUser>("GET", "/api/auth/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      setUser(null);
      enterLogin();
      return;
    }
    const networkFailure = err instanceof ApiError && err.status === 0;
    const cached = networkFailure || navigator.onLine === false
      ? readCachedUser()
      : null;
    if (!cached) {
      showBootError(err instanceof Error ? err.message : String(err));
      return;
    }
    user = cached;
  }
  if (!user) {
    setUser(null);
    enterLogin();
    return;
  }
  setUser(user);
  await loadBootstrap();
  if (state.loadError) {
    showBootError(state.loadError);
    return;
  }
  await loadOfflineQueue();
  buildShell();
  renderRoute();
  void flushQueuedActions(false);
}

setUnauthorizedHandler(() => {
  if (!state.user) return;
  clearUser();
  enterLogin();
});

window.addEventListener("hashchange", (event) => {
  let oldHash = "";
  try {
    oldHash = new URL(event.oldURL).hash;
  } catch {
    oldHash = "";
  }
  trackListNavigation(oldHash, window.location.hash);
  renderRoute();
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  const sheet = document.querySelector<HTMLElement>(".account-sheet:not([hidden])");
  if (!sheet) return;
  event.preventDefault();
  closeAccountSheet(sheet);
});

subscribeOfflineQueue(() => updateQueueUI());
window.addEventListener("online", () => {
  syncOfflineBanner();
  void flushQueuedActions(false);
  void refreshUnreadCount();
});
window.setInterval(() => {
  if (!state.user) return;
  if (document.visibilityState !== "visible") return;
  if (navigator.onLine === false) return;
  void refreshUnreadCount();
}, 60000);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && state.user) void refreshUnreadCount();
});
window.addEventListener("offline", () => {
  syncOfflineBanner();
  updateQueueUI();
});

function registerServiceWorker(): void {
  if (!("serviceWorker" in navigator)) return;
  const register = (): void => {
    void navigator.serviceWorker.register("/sw.js").catch(() => {
      // Offline support is best-effort; the app still works online.
    });
  };
  if (document.readyState === "complete") register();
  else window.addEventListener("load", register, { once: true });
}

registerServiceWorker();
void boot();
