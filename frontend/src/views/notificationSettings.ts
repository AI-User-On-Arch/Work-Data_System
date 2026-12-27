import { api, ApiError } from "../api.js";
import { clear, el, errorBox } from "../dom.js";

interface NotificationConfig {
  overdue_after_days: number;
  repeat_every_days: number;
  stop_on_done: boolean;
  webhook_url: string | null;
  updated_at?: string;
}

interface DigestResult {
  today?: string;
  created?: number;
  escalations?: number;
  webhook_sent?: number;
  emails_sent?: number;
}

function errorText(err: unknown): string {
  if (err instanceof ApiError && err.status === 403) {
    return "Admin access required.";
  }
  return err instanceof Error ? err.message : String(err);
}

function num(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function validateWebhook(raw: string): string {
  const url = raw.trim();
  if (!url) return "";
  if (url.length > 2000) return "Webhook URL must be 2000 characters or fewer.";
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return "Webhook URL must be an http(s) URL.";
    }
    if (!parsed.hostname) return "Webhook URL must be a valid http(s) URL.";
  } catch {
    return "Webhook URL must be a valid http(s) URL.";
  }
  return "";
}

export function renderNotificationSettings(host: HTMLElement): void {
  let config: NotificationConfig | null = null;
  let loading = true;
  let loadError = "";
  let requestId = 0;

  let overdueDraft = "3";
  let repeatDraft = "7";
  let stopDraft = true;
  let webhookDraft = "";

  let saving = false;
  let saveError = "";
  let saveNotice = "";
  let saveNoticeEl: HTMLElement | null = null;

  function clearSaveNotice(): void {
    if (!saveNotice) return;
    saveNotice = "";
    saveNoticeEl?.remove();
    saveNoticeEl = null;
  }

  let digestBusy = false;
  let digestError = "";
  let digestResult: DigestResult | null = null;
  let todayDraft = "";

  async function loadConfig(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    render();
    try {
      const data = await api<{ config?: Partial<NotificationConfig> }>(
        "GET",
        "/api/admin/notifications/config",
      );
      if (id !== requestId) return;
      const cfg = data?.config ?? {};
      config = {
        overdue_after_days: num(cfg.overdue_after_days, 3),
        repeat_every_days: num(cfg.repeat_every_days, 7),
        stop_on_done: cfg.stop_on_done !== false,
        webhook_url: typeof cfg.webhook_url === "string" ? cfg.webhook_url : null,
        updated_at: typeof cfg.updated_at === "string" ? cfg.updated_at : undefined,
      };
      overdueDraft = String(config.overdue_after_days);
      repeatDraft = String(config.repeat_every_days);
      stopDraft = config.stop_on_done;
      webhookDraft = config.webhook_url ?? "";
    } catch (err) {
      if (id !== requestId) return;
      config = null;
      loadError = errorText(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
      }
    }
  }

  async function saveConfig(): Promise<void> {
    if (saving) return;
    saveError = "";
    saveNotice = "";
    const overdueText = overdueDraft.trim();
    const repeatText = repeatDraft.trim();
    if (!/^\d+$/.test(overdueText)) {
      saveError = "Overdue days must be a whole number between 0 and 365.";
      render();
      return;
    }
    const overdue = Number(overdueText);
    if (!Number.isInteger(overdue) || overdue < 0 || overdue > 365) {
      saveError = "Overdue days must be a whole number between 0 and 365.";
      render();
      return;
    }
    if (!/^\d+$/.test(repeatText)) {
      saveError = "Repeat days must be a whole number between 1 and 365.";
      render();
      return;
    }
    const repeat = Number(repeatText);
    if (!Number.isInteger(repeat) || repeat < 1 || repeat > 365) {
      saveError = "Repeat days must be a whole number between 1 and 365.";
      render();
      return;
    }
    const webhookError = validateWebhook(webhookDraft);
    if (webhookError) {
      saveError = webhookError;
      render();
      return;
    }
    const webhook = webhookDraft.trim() || null;
    saving = true;
    render();
    try {
      const data = await api<{ config?: Partial<NotificationConfig> }>(
        "PATCH",
        "/api/admin/notifications/config",
        {
          overdue_after_days: overdue,
          repeat_every_days: repeat,
          stop_on_done: stopDraft,
          webhook_url: webhook,
        },
      );
      const cfg = data?.config ?? {};
      config = {
        overdue_after_days: num(cfg.overdue_after_days, overdue),
        repeat_every_days: num(cfg.repeat_every_days, repeat),
        stop_on_done:
          typeof cfg.stop_on_done === "boolean" ? cfg.stop_on_done : stopDraft,
        webhook_url: typeof cfg.webhook_url === "string" ? cfg.webhook_url : null,
        updated_at: typeof cfg.updated_at === "string" ? cfg.updated_at : undefined,
      };
      overdueDraft = String(config.overdue_after_days);
      repeatDraft = String(config.repeat_every_days);
      stopDraft = config.stop_on_done;
      webhookDraft = config.webhook_url ?? "";
      saveNotice = "Settings saved.";
    } catch (err) {
      saveError = errorText(err);
    } finally {
      saving = false;
      render();
    }
  }

  async function runDigest(): Promise<void> {
    if (digestBusy) return;
    digestBusy = true;
    digestError = "";
    digestResult = null;
    render();
    try {
      const payload: Record<string, unknown> = {};
      if (todayDraft) payload.today = todayDraft;
      const res = await api<DigestResult>(
        "POST",
        "/api/notifications/run-digest",
        payload,
      );
      digestResult = res && typeof res === "object" ? res : {};
    } catch (err) {
      digestError = errorText(err);
    } finally {
      digestBusy = false;
      render();
    }
  }

  function render(): void {
    clear(host);
    if (loading && !config) {
      host.appendChild(
        el("p", { class: "muted small" }, "Loading notification settings…"),
      );
      return;
    }
    if (loadError) {
      host.appendChild(
        el(
          "div",
          { class: "notif-settings-block" },
          errorBox(loadError),
          el(
            "div",
            { class: "form-actions" },
            el(
              "button",
              {
                class: "btn",
                type: "button",
                onclick: () => {
                  void loadConfig();
                },
              },
              "Retry",
            ),
          ),
        ),
      );
      return;
    }
    if (!config) return;

    const overdueInput = el("input", {
      class: "input",
      id: "notif-overdue",
      type: "number",
      min: 0,
      max: 365,
      step: 1,
      value: overdueDraft,
      disabled: saving,
      oninput: (event: Event) => {
        overdueDraft = (event.target as HTMLInputElement).value;
        clearSaveNotice();
      },
    });
    const repeatInput = el("input", {
      class: "input",
      id: "notif-repeat",
      type: "number",
      min: 1,
      max: 365,
      step: 1,
      value: repeatDraft,
      disabled: saving,
      oninput: (event: Event) => {
        repeatDraft = (event.target as HTMLInputElement).value;
        clearSaveNotice();
      },
    });
    const stopInput = el("input", {
      id: "notif-stop",
      type: "checkbox",
      checked: stopDraft,
      disabled: saving,
      onchange: (event: Event) => {
        stopDraft = (event.target as HTMLInputElement).checked;
        clearSaveNotice();
      },
    });
    const webhookInput = el("input", {
      class: "input",
      id: "notif-webhook",
      type: "url",
      maxLength: 2000,
      placeholder: "https://example.com/hook (optional)",
      value: webhookDraft,
      disabled: saving,
      oninput: (event: Event) => {
        webhookDraft = (event.target as HTMLInputElement).value;
        clearSaveNotice();
      },
    });

    const settingsBlock = el(
      "section",
      { class: "notif-settings-block", "aria-label": "Notification settings" },
      el("h3", null, "Digest and escalation settings"),
      el(
        "p",
        { class: "muted small" },
        "Controls overdue escalation, how often escalations repeat, and the optional outbound webhook. Digest notifications themselves are created by Run digest now.",
      ),
      el(
        "div",
        { class: "notif-settings-grid" },
        el(
          "div",
          { class: "field" },
          el(
            "label",
            { class: "field-label", for: "notif-overdue" },
            "Escalate overdue work after (days)",
          ),
          overdueInput,
          el(
            "p",
            { class: "muted small" },
            "0 escalates as soon as work is overdue; minimum 0, maximum 365.",
          ),
        ),
        el(
          "div",
          { class: "field" },
          el(
            "label",
            { class: "field-label", for: "notif-repeat" },
            "Repeat escalations every (days)",
          ),
          repeatInput,
          el(
            "p",
            { class: "muted small" },
            "Minimum 1, maximum 365 days between repeats for the same item.",
          ),
        ),
      ),
      el(
        "div",
        { class: "field" },
        el(
          "label",
          { class: "check-label", for: "notif-stop" },
          stopInput,
          el("span", null, "Stop escalation reminders when work is done"),
        ),
      ),
      el(
        "div",
        { class: "field" },
        el(
          "label",
          { class: "field-label", for: "notif-webhook" },
          "Webhook URL (optional)",
        ),
        webhookInput,
        el(
          "p",
          { class: "muted small" },
          "Receives assigned, overdue and completed events. Leave empty to disable.",
        ),
      ),
      el(
        "div",
        { class: "notif-readonly" },
        el("span", { class: "field-label" }, "Email (SMTP)"),
        el(
          "p",
          { class: "muted small" },
          "Configured by the server environment (WD_SMTP_*) and read-only here. Emails are sent only when SMTP is set on the server.",
        ),
      ),
      saveError ? errorBox(saveError) : null,
      saveNotice
        ? (saveNoticeEl = el("p", { class: "inline-message inline-ok", role: "status" }, saveNotice))
        : ((saveNoticeEl = null), null),
      el(
        "div",
        { class: "form-actions notif-settings-actions" },
        el(
          "button",
          {
            class: "btn btn-primary notif-save-btn",
            type: "button",
            disabled: saving,
            onclick: () => {
              void saveConfig();
            },
          },
          saving ? "Saving…" : "Save settings",
        ),
      ),
    );

    const todayInput = el("input", {
      class: "input",
      id: "notif-today",
      type: "date",
      value: todayDraft,
      disabled: digestBusy,
      oninput: (event: Event) => {
        todayDraft = (event.target as HTMLInputElement).value;
      },
    });

    const digestBlock = el(
      "section",
      { class: "notif-settings-block", "aria-label": "Run digest" },
      el("h3", null, "Run digest now"),
      el(
        "p",
        { class: "muted small" },
        "Scans open work for due-soon, overdue, blocked and assigned notifications plus escalations. Safe to repeat: dedupe is per recipient, item, kind and day.",
      ),
      el(
        "div",
        { class: "notif-digest-form" },
        el(
          "div",
          { class: "field" },
          el("label", { class: "field-label", for: "notif-today" }, "As of date (optional)"),
          todayInput,
        ),
        el(
          "button",
          {
            class: "btn notif-digest-btn",
            type: "button",
            disabled: digestBusy,
            onclick: () => {
              void runDigest();
            },
          },
          digestBusy ? "Running…" : "Run digest now",
        ),
      ),
      digestError ? errorBox(digestError) : null,
      digestResult ? renderDigestResult(digestResult) : null,
    );

    host.appendChild(settingsBlock);
    host.appendChild(digestBlock);
  }

  function renderDigestResult(res: DigestResult): HTMLElement {
    const created = num(res.created, 0);
    const escalations = num(res.escalations, 0);
    const webhookSent = num(res.webhook_sent, 0);
    const emailsSent = num(res.emails_sent, 0);
    const day = typeof res.today === "string" && res.today ? res.today : "today";
    const stats: { value: number; label: string }[] = [
      { value: created, label: "Notifications created" },
      { value: escalations, label: "Escalations" },
      { value: webhookSent, label: "Webhooks sent" },
      { value: emailsSent, label: "Emails sent" },
    ];
    return el(
      "div",
      { class: "notif-digest-result", role: "status", "aria-live": "polite" },
      el(
        "p",
        { class: "inline-message inline-ok" },
        `Digest run complete for ${day}: ${created} notification${created === 1 ? "" : "s"} created, ${escalations} escalation${escalations === 1 ? "" : "s"}.`,
      ),
      el(
        "div",
        { class: "notif-digest-grid" },
        stats.map((entry) =>
          el(
            "div",
            { class: "notif-digest-stat" },
            el("strong", null, String(entry.value)),
            el("span", null, entry.label),
          ),
        ),
      ),
    );
  }

  render();
  void loadConfig();
}
