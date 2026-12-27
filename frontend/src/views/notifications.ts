import { api, ApiError } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { formatDateTime } from "../format.js";
import { state } from "../state.js";
import type {
  AppNotification,
  NotificationsResult,
} from "../types.js";

const KIND_LABELS: Record<string, string> = {
  due_soon: "Due soon",
  overdue: "Overdue",
  blocked: "Blocked",
  assigned: "Assigned",
  comment: "Comment",
  digest: "Digest",
};

const KIND_CLASSES: Record<string, string> = {
  due_soon: "due-soon",
  overdue: "overdue",
  blocked: "blocked",
  assigned: "assigned",
  comment: "comment",
  digest: "digest",
};

function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? (kind ? kind.replace(/[_-]+/g, " ") : "Update");
}

function kindClass(kind: string): string {
  return KIND_CLASSES[kind] ?? "other";
}

function safeHashLink(link: string | null | undefined): string | null {
  const raw = (link ?? "").trim();
  if (!raw) return null;
  if (raw.startsWith("#/")) return raw;
  if (raw.startsWith("#")) return null;
  if (raw.includes(":")) return null;
  const path = raw.replace(/^\/+/, "");
  return path ? `#/${path}` : null;
}

interface ReadResult {
  notification?: AppNotification;
  unread_count?: number;
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export function renderNotifications(
  container: HTMLElement,
  onUnreadChange?: (count: number) => void,
): void {
  let notifications: AppNotification[] | null = null;
  let unreadCount = 0;
  let loading = true;
  let loadError = "";
  let actionError = "";
  let requestId = 0;
  let markingAll = false;
  const marking = new Set<string>();

  const routeActive = (): boolean => {
    const raw = window.location.hash.replace(/^#/, "") || "/";
    const path = raw.split("?")[0] || "/";
    return path === "/notifications";
  };

  function applyUnread(count: number): void {
    unreadCount = Math.max(0, Math.trunc(Number.isFinite(count) ? count : 0));
    onUnreadChange?.(unreadCount);
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    render();
    try {
      const data = await api<NotificationsResult>("GET", "/api/notifications");
      if (id !== requestId) return;
      const list = Array.isArray(data?.notifications) ? data.notifications : [];
      notifications = list.slice().sort((a, b) => {
        const byTime = (b.created_at || "").localeCompare(a.created_at || "");
        return byTime || (b.id || "").localeCompare(a.id || "");
      });
      const derived = notifications.filter((entry) => !entry.read_at).length;
      applyUnread(
        typeof data?.unread_count === "number" ? data.unread_count : derived,
      );
    } catch (err) {
      if (id !== requestId) return;
      loadError = errorText(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
      }
    }
  }

  async function markRead(notification: AppNotification): Promise<void> {
    if (notification.read_at || marking.has(notification.id) || markingAll) return;
    marking.add(notification.id);
    actionError = "";
    render();
    let reload = false;
    try {
      const res = await api<ReadResult | null>(
        "POST",
        `/api/notifications/${encodeURIComponent(notification.id)}/read`,
      );
      const updated = res && typeof res === "object" ? res.notification : null;
      notifications = (notifications ?? []).map((entry) => {
        if (entry.id !== notification.id) return entry;
        if (updated && typeof updated === "object") return { ...entry, ...updated };
        return { ...entry, read_at: new Date().toISOString() };
      });
      const serverCount =
        res && typeof res === "object" && typeof res.unread_count === "number"
          ? res.unread_count
          : null;
      if (serverCount !== null) applyUnread(serverCount);
      else applyUnread(Math.max(0, unreadCount - 1));
    } catch (err) {
      actionError = errorText(err);
      if (err instanceof ApiError && err.status === 404) reload = true;
    } finally {
      marking.delete(notification.id);
      render();
    }
    if (reload) void load();
  }

  async function markAllRead(): Promise<void> {
    if (markingAll || loading || marking.size > 0) return;
    if (!notifications || notifications.length === 0 || unreadCount === 0) return;
    markingAll = true;
    actionError = "";
    render();
    try {
      await api<unknown>("POST", "/api/notifications/read-all");
      const now = new Date().toISOString();
      notifications = (notifications ?? []).map((entry) =>
        entry.read_at ? entry : { ...entry, read_at: now },
      );
      applyUnread(0);
    } catch (err) {
      actionError = errorText(err);
    } finally {
      markingAll = false;
      render();
    }
  }

  function notificationRow(notification: AppNotification): HTMLElement {
    const unread = !notification.read_at;
    const pending = marking.has(notification.id);
    const href = safeHashLink(notification.link);
    const title = notification.title || "(no title)";
    const titleNode = href
      ? el(
          "a",
          {
            class: "notif-link",
            href,
            onclick: () => {
              if (!unread) return;
              window.setTimeout(() => {
                void markRead(notification);
              }, 0);
            },
          },
          title,
        )
      : el("span", { class: "notif-title-text" }, title);

    const actions: HTMLElement[] = [];
    if (unread) {
      actions.push(
        el(
          "button",
          {
            class: "btn btn-quiet notif-action notif-mark-read",
            type: "button",
            disabled: pending || markingAll,
            onclick: () => {
              void markRead(notification);
            },
          },
          pending ? "Marking…" : "Mark read",
        ),
      );
    }

    return el(
      "li",
      { class: `notif-row${unread ? " unread" : ""}` },
      el(
        "span",
        { class: `notif-kind notif-kind-${kindClass(notification.kind)}` },
        kindLabel(notification.kind),
      ),
      el(
        "div",
        { class: "notif-main" },
        el(
          "div",
          { class: "notif-top" },
          unread
            ? el("span", { class: "notif-dot", "aria-label": "Unread" })
            : null,
          el("div", { class: "notif-title" }, titleNode),
          el(
            "time",
            {
              class: "notif-time muted small",
              dateTime: notification.created_at || undefined,
            },
            formatDateTime(notification.created_at),
          ),
        ),
        notification.body
          ? el("p", { class: "notif-body" }, notification.body)
          : null,
        actions.length > 0
          ? el("div", { class: "notif-actions" }, actions)
          : null,
      ),
    );
  }

  function render(): void {
    if (!routeActive()) return;
    clear(container);
    const page = el("div", { class: "page notifications-page" });
    const list = notifications ?? [];
    const loaded = notifications !== null;
    const subtitle = !loaded && loading
      ? "In-app updates about your work."
      : unreadCount > 0
        ? `${unreadCount} unread notification${unreadCount === 1 ? "" : "s"}`
        : "No unread notifications.";

    const markAll = el(
      "button",
      {
        class: "btn notif-mark-all",
        type: "button",
        disabled:
          loading || markingAll || marking.size > 0 || !loaded || unreadCount === 0,
        onclick: () => {
          void markAllRead();
        },
      },
      markingAll ? "Marking…" : "Mark all read",
    );

    const headerActions: Array<HTMLElement> = [];
    if (state.user?.role === "admin") {
      headerActions.push(
        el(
          "a",
          {
            class: "btn notif-settings-link",
            href: "#/settings/notifications",
          },
          "Notification settings",
        ),
      );
    }
    headerActions.push(markAll);
    page.appendChild(
      el(
        "header",
        { class: "page-header with-action" },
        el(
          "div",
          null,
          el("h1", null, "Notifications"),
          el("p", { class: "page-sub" }, subtitle),
        ),
        el("div", { class: "notif-header-actions" }, headerActions),
      ),
    );

    if (actionError) {
      page.appendChild(
        el("div", { class: "notif-action-error" }, errorBox(actionError)),
      );
    }

    if (loading && !loaded) {
      page.appendChild(
        el("div", { class: "card loading-card" }, "Loading notifications…"),
      );
      container.appendChild(page);
      return;
    }

    if (loadError) {
      page.appendChild(
        el(
          "div",
          { class: "card notif-error-card" },
          errorBox(loadError),
          el(
            "div",
            { class: "notif-error-actions" },
            el(
              "button",
              {
                class: "btn",
                type: "button",
                onclick: () => {
                  void load();
                },
              },
              "Retry",
            ),
          ),
        ),
      );
      container.appendChild(page);
      return;
    }

    if (list.length === 0) {
      page.appendChild(
        el(
          "div",
          { class: "card empty-card notif-empty" },
          el("p", { class: "empty-state" }, "No notifications yet."),
        ),
      );
      container.appendChild(page);
      return;
    }

    page.appendChild(
      el(
        "section",
        { class: "card notif-card", "aria-label": "Notifications list" },
        el("ul", { class: "notif-list" }, list.map(notificationRow)),
      ),
    );
    container.appendChild(page);
  }

  render();
  void load();
}
