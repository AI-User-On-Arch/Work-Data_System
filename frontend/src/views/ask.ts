import { api, apiUpload, ApiError } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { state } from "../state.js";
import type { AskAction, AskResult, AskSource } from "../types.js";

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  sources?: AskSource[];
  actions?: AskAction[];
  queries?: unknown[];
  notFound?: boolean;
  truncated?: boolean;
}

interface QueryAskResult {
  answer?: unknown;
  queries?: unknown;
  citations?: unknown;
}

const QUERY_NOT_FOUND_ANSWER = "Not found in Work Data.";
const QUERY_ASK_MAX_CITATIONS = 12;

const DEFAULT_QUESTION =
  "What should I ask you, and what's the current information?";
const MAX_PROMPTS = 4;
const LIMIT_NOTE =
  "This conversation has 4 questions — start a new one to keep asking.";

function onAskRoute(): boolean {
  const raw = window.location.hash.replace(/^#/, "");
  return (raw.split("?")[0] || "/") === "/ask";
}

function readItemIdFromHash(): string {
  const raw = window.location.hash.replace(/^#/, "");
  const qIndex = raw.indexOf("?");
  if (qIndex < 0) return "";
  const params = new URLSearchParams(raw.slice(qIndex + 1));
  return (params.get("item_id") ?? params.get("item") ?? "").trim();
}

function actionKind(action: AskAction): string {
  return (action.type ?? action.kind ?? action.action ?? "").trim();
}

function actionTarget(action: AskAction): string {
  return (action.id ?? action.target_id ?? action.item_id ?? action.context_id ?? "").trim();
}

function actionHref(action: AskAction): string | null {
  const kind = actionKind(action);
  const target = actionTarget(action);
  if (!target) return null;
  if (kind === "open_item") return `#/work/${encodeURIComponent(target)}`;
  if (kind === "open_context") return `#/context/${encodeURIComponent(target)}`;
  if (kind === "open_images") return `#/work/${encodeURIComponent(target)}?focus=photos`;
  return null;
}

function actionLabel(action: AskAction, kind: string): string {
  const label = (action.label ?? "").trim();
  if (label) return label;
  if (kind === "open_images") return "Open photos";
  if (kind === "open_context") return "Open context";
  return "Open work item";
}

function sourceHref(source: AskSource): string | null {
  const kind = (source.kind || "").toLowerCase();
  if (kind === "context") return `#/context/${encodeURIComponent(source.id)}`;
  if (kind === "event") return null;
  return `#/work/${encodeURIComponent(source.id)}`;
}

function citationSource(raw: unknown): AskSource | null {
  if (typeof raw === "string") {
    const id = raw.trim();
    if (!id) return null;
    const kind = id.startsWith("evt_") ? "event" : "item";
    return { kind, id, title: "" };
  }
  if (!raw || typeof raw !== "object") return null;
  const rec = raw as Record<string, unknown>;
  const idValue =
    typeof rec.id === "string"
      ? rec.id
      : typeof rec.item_id === "string"
        ? rec.item_id
        : "";
  const id = idValue.trim();
  if (!id) return null;
  const rawKind =
    typeof rec.kind === "string"
      ? rec.kind
      : typeof rec.type === "string"
        ? rec.type
        : "";
  const kind = rawKind.toLowerCase().includes("context")
    ? "context"
    : rawKind.toLowerCase().includes("event") || id.startsWith("evt_")
      ? "event"
      : "item";
  const title =
    typeof rec.title === "string"
      ? rec.title.trim()
      : typeof rec.name === "string"
        ? rec.name.trim()
        : "";
  return { kind, id, title };
}

function extractQuerySources(raw: unknown): AskSource[] {
  if (!Array.isArray(raw)) return [];
  const out: AskSource[] = [];
  const seen = new Set<string>();
  for (const entry of raw) {
    const source = citationSource(entry);
    if (!source) continue;
    const key = `${source.kind}:${source.id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(source);
  }
  return out;
}

async function enrichCitationTitles(sources: AskSource[]): Promise<void> {
  const pending = sources
    .filter((source) => source.kind === "item" && !source.title)
    .slice(0, QUERY_ASK_MAX_CITATIONS);
  if (pending.length === 0) return;
  await Promise.all(
    pending.map(async (source) => {
      try {
        const item = await api<{ title?: unknown }>(
          "GET",
          `/api/query/items/${encodeURIComponent(source.id)}`,
        );
        if (item && typeof item.title === "string" && item.title.trim()) {
          source.title = item.title.trim();
        }
      } catch {
        // Keep the id as the chip label when the item cannot be resolved.
      }
    }),
  );
}

function formatQueryDetail(raw: unknown): string {
  if (!raw || typeof raw !== "object") return String(raw ?? "");
  const rec = raw as Record<string, unknown>;
  const endpoint =
    typeof rec.endpoint === "string"
      ? rec.endpoint
      : typeof rec.route === "string"
        ? rec.route
        : "items";
  const params =
    rec.params && typeof rec.params === "object" && !Array.isArray(rec.params)
      ? (rec.params as Record<string, unknown>)
      : {};
  const parts = Object.entries(params).map(([key, value]) => {
    const text =
      typeof value === "string"
        ? value
        : value === null || value === undefined
          ? ""
          : JSON.stringify(value);
    return `${key}=${text}`;
  });
  return parts.length > 0 ? `${endpoint} · ${parts.join(", ")}` : endpoint;
}

function queryFallbackStatus(err: unknown): boolean {
  if (!(err instanceof ApiError)) return false;
  // Older builds lack /api/query/ask (404/405/501) or restricted it to admins (403).
  return (
    err.status === 404 ||
    err.status === 405 ||
    err.status === 501 ||
    err.status === 403
  );
}

function queryErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 503) {
      return err.message || "Ask AI is not configured.";
    }
    if (err.status === 429) {
      return err.message || "Too many questions — wait a minute and try again.";
    }
    if (err.status === 504) return err.message || "AI request timed out. Try again.";
    if (err.status === 502) return err.message || "AI is not available right now. Try again.";
  }
  return err instanceof Error ? err.message : String(err);
}

function preferredMimeType(): string {
  const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/wav"];
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "";
  }
  for (const type of candidates) {
    try {
      if (MediaRecorder.isTypeSupported(type)) return type;
    } catch {
      // Ignore unsupported type checks.
    }
  }
  return "";
}

export function renderAsk(container: HTMLElement): void {
  const askEnabled = Boolean(state.config?.ask_enabled);
  const sttEnabled = Boolean(state.config?.stt_enabled);
  const itemId = readItemIdFromHash();

  const messages: ChatMessage[] = [];
  let draft = "";
  let busy = false;
  let pendingQuestion = "";
  let error = "";
  let focusComposer = false;
  let previewSubmitNote = "";
  let previewPrompts = 0;
  let shouldScrollThread = false;

  let startingMic = false;
  let recording = false;
  let transcribing = false;
  let recorder: MediaRecorder | null = null;
  let mediaStream: MediaStream | null = null;
  let audioChunks: Blob[] = [];
  let discardRecording = false;
  let activeHashListener: (() => void) | null = null;

  function stopMedia(): void {
    if (mediaStream) {
      for (const track of mediaStream.getTracks()) track.stop();
      mediaStream = null;
    }
    if (activeHashListener) {
      window.removeEventListener("hashchange", activeHashListener);
      activeHashListener = null;
    }
  }

  function cancelRecording(renderNow = true): void {
    if (!recording && !startingMic) return;
    discardRecording = true;
    startingMic = false;
    recording = false;
    const active = recorder;
    recorder = null;
    if (active) {
      active.onstop = null;
      active.ondataavailable = null;
      active.onerror = null;
      if (active.state !== "inactive") {
        try {
          active.stop();
        } catch {
          // Ignore stop errors while cleaning up.
        }
      }
    }
    audioChunks = [];
    stopMedia();
    if (renderNow && onAskRoute()) render();
  }

  async function startRecording(): Promise<void> {
    if (startingMic || recording || transcribing || busy) return;
    error = "";
    if (
      typeof navigator.mediaDevices?.getUserMedia !== "function" ||
      typeof MediaRecorder === "undefined"
    ) {
      error = "Voice recording is not supported in this browser.";
      render();
      return;
    }
    startingMic = true;
    render();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!startingMic || !onAskRoute()) {
        for (const track of stream.getTracks()) track.stop();
        return;
      }
      mediaStream = stream;
      const mimeType = preferredMimeType();
      recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);
      audioChunks = [];
      discardRecording = false;
      recorder.ondataavailable = (event: BlobEvent) => {
        if (event.data && event.data.size > 0) audioChunks.push(event.data);
      };
      recorder.onerror = () => {
        error = "Recording failed.";
        cancelRecording();
      };
      recorder.onstop = () => {
        void finishRecording();
      };
      recorder.start();
      startingMic = false;
      recording = true;
      const onHashChange = (): void => {
        if (!onAskRoute()) cancelRecording(false);
      };
      activeHashListener = onHashChange;
      window.addEventListener("hashchange", onHashChange);
      render();
    } catch (err) {
      const stillStarting = startingMic;
      startingMic = false;
      recording = false;
      stopMedia();
      const name = err instanceof DOMException ? err.name : "";
      if (stillStarting) {
        if (name === "NotAllowedError" || name === "SecurityError") {
          error = "Microphone permission was denied.";
        } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
          error = "No microphone was found.";
        } else {
          error = err instanceof Error ? err.message : String(err);
        }
      }
      if (stillStarting && onAskRoute()) render();
    }
  }

  function stopRecording(): void {
    if (!recording || !recorder) return;
    discardRecording = false;
    recording = false;
    transcribing = true;
    if (recorder.state !== "inactive") {
      recorder.stop();
    } else {
      void finishRecording();
      return;
    }
    render();
  }

  async function finishRecording(): Promise<void> {
    const finished = recorder;
    const mimeType = finished?.mimeType || "audio/webm";
    const collected = audioChunks;
    audioChunks = [];
    recorder = null;
    stopMedia();
    recording = false;
    if (discardRecording) {
      discardRecording = false;
      transcribing = false;
      if (onAskRoute()) render();
      return;
    }
    const blob = new Blob(collected, { type: mimeType });
    if (blob.size === 0) {
      transcribing = false;
      error = "No audio was recorded.";
      if (onAskRoute()) render();
      return;
    }
    transcribing = true;
    if (onAskRoute()) render();
    try {
      const form = new FormData();
      const ext = mimeType.includes("wav") ? "wav" : mimeType.includes("ogg") ? "ogg" : "webm";
      form.append("file", blob, `voice.${ext}`);
      const result = await apiUpload<{ text: string }>("/api/stt", form);
      if (!onAskRoute()) return;
      transcribing = false;
      const transcript = (result.text ?? "").trim();
      if (!transcript) {
        error = "No speech was recognized.";
        render();
        return;
      }
      draft = draft.trim() ? `${draft.trim()} ${transcript}` : transcript;
      error = "";
      focusComposer = true;
      render();
    } catch (err) {
      if (!onAskRoute()) return;
      transcribing = false;
      error = err instanceof Error ? err.message : String(err);
      render();
    }
  }

  async function askLegacy(question: string): Promise<ChatMessage> {
    const conversation = messages.map((message) => ({
      role: message.role,
      content: message.content,
    }));
    const payload: Record<string, unknown> = { question };
    if (conversation.length > 0) payload.conversation = conversation;
    if (itemId) payload.item_id = itemId;
    const result = await api<AskResult>("POST", "/api/ask", payload);
    return {
      role: "assistant",
      content: (result.answer ?? "").trim() || "No answer returned.",
      sources: Array.isArray(result.sources) ? result.sources : [],
      actions: Array.isArray(result.actions) ? result.actions : [],
      notFound: Boolean(result.not_found),
      truncated: Boolean(result.truncated),
    };
  }

  async function askViaQueryPlanner(question: string): Promise<ChatMessage> {
    const result = await api<QueryAskResult>("POST", "/api/query/ask", { question });
    const data =
      result && typeof result === "object" && !Array.isArray(result)
        ? result
        : ({} as QueryAskResult);
    const rawAnswer = typeof data.answer === "string" ? data.answer.trim() : "";
    const queries = Array.isArray(data.queries) ? data.queries : [];
    const sources = extractQuerySources(data.citations);
    await enrichCitationTitles(sources);
    const notFound =
      sources.length === 0 &&
      (rawAnswer.toLowerCase() === QUERY_NOT_FOUND_ANSWER.toLowerCase() ||
        /^not found\b/i.test(rawAnswer));
    return {
      role: "assistant",
      content: rawAnswer || "No answer returned.",
      sources,
      queries,
      notFound,
    };
  }

  function sentPromptCount(): number {
    const sent = messages.filter((message) => message.role === "user").length;
    return sent + (pendingQuestion ? 1 : 0);
  }

  function newConversation(): void {
    if (busy) return;
    messages.length = 0;
    draft = "";
    error = "";
    pendingQuestion = "";
    previewSubmitNote = "";
    previewPrompts = 0;
    shouldScrollThread = false;
    focusComposer = true;
    render();
    if (askEnabled) void submit(DEFAULT_QUESTION);
  }

  async function submit(questionArg?: string): Promise<void> {
    if (busy || startingMic || recording || transcribing) return;
    if (sentPromptCount() >= MAX_PROMPTS) return;
    const question = (questionArg ?? draft).trim();
    if (!question) {
      error = "Type a question first.";
      render();
      return;
    }
    busy = true;
    error = "";
    pendingQuestion = question;
    shouldScrollThread = true;
    render();
    try {
      let message: ChatMessage;
      try {
        message = await askViaQueryPlanner(question);
      } catch (err) {
        if (!queryFallbackStatus(err)) throw err;
        // Older builds without the query planner (or admin-only query routes).
        message = await askLegacy(question);
      }
      if (!onAskRoute()) return;
      messages.push({ role: "user", content: question });
      messages.push(message);
      draft = "";
      pendingQuestion = "";
      busy = false;
      focusComposer = true;
      shouldScrollThread = true;
      render();
    } catch (err) {
      if (!onAskRoute()) return;
      busy = false;
      pendingQuestion = "";
      error = queryErrorMessage(err);
      focusComposer = true;
      render();
    }
  }

  function messageNode(message: ChatMessage): HTMLElement {
    const wrap = el("div", { class: `ask-msg ask-msg-${message.role}` });
    wrap.appendChild(
      el(
        "div",
        { class: `ask-bubble${message.notFound ? " ask-not-found" : ""}` },
        message.content,
      ),
    );
    if (message.role === "assistant") {
      const sources = message.sources ?? [];
      if (sources.length > 0) {
        wrap.appendChild(
          el(
            "div",
            { class: "ask-sources" },
            el("span", { class: "ask-sources-label" }, "Sources"),
            sources.map((source) => {
              const href = sourceHref(source);
              const isEvent = source.kind === "event";
              const titleAttr =
                source.kind === "context"
                  ? "Imported context"
                  : isEvent
                    ? "Activity log entry"
                    : "Work item";
              const label = isEvent
                ? `Event ${source.id}`
                : source.title || source.id;
              if (!href) {
                return el(
                  "span",
                  {
                    class: "ask-source-chip ask-source-chip-muted",
                    title: titleAttr,
                  },
                  label,
                );
              }
              return el(
                "a",
                {
                  class: "ask-source-chip",
                  href,
                  title: titleAttr,
                },
                label,
              );
            }),
          ),
        );
      }
      const actionNodes = (message.actions ?? [])
        .map((action) => {
          const kind = actionKind(action);
          const href = actionHref(action);
          if (!href) return null;
          return el(
            "a",
            { class: "btn btn-ghost ask-action-btn", href },
            actionLabel(action, kind),
          );
        })
        .filter((node): node is HTMLAnchorElement => node !== null);
      if (actionNodes.length > 0) {
        wrap.appendChild(el("div", { class: "ask-actions" }, actionNodes));
      }
      const queries = message.queries ?? [];
      if (queries.length > 0) {
        const details = el("details", { class: "ask-query-details" });
        details.appendChild(
          el(
            "summary",
            null,
            `Query details (${queries.length})`,
          ),
        );
        details.appendChild(
          el(
            "ul",
            { class: "ask-query-list" },
            queries.map((entry) =>
              el("li", null, formatQueryDetail(entry)),
            ),
          ),
        );
        wrap.appendChild(details);
      }
      if (message.truncated) {
        wrap.appendChild(
          el("p", { class: "muted small ask-truncated" }, "Sources were shortened to fit the context."),
        );
      }
    }
    return wrap;
  }

  function previewBubble(
    role: "user" | "assistant",
    content: string,
    chips?: string[],
  ): HTMLElement {
    const msg = el(
      "div",
      { class: `ask-msg ask-msg-${role} ai-preview-msg` },
      el("span", { class: "ai-preview-example-tag" }, "Example"),
      el("div", { class: "ask-bubble" }, content),
    );
    if (role === "assistant" && chips && chips.length > 0) {
      msg.appendChild(
        el(
          "div",
          { class: "ask-sources ai-preview-chips" },
          el("span", { class: "ask-sources-label" }, "Sources"),
          chips.map((label) =>
            el(
              "span",
              {
                class: "ask-source-chip ask-source-chip-muted",
                title: "Example citation",
              },
              label,
            ),
          ),
        ),
      );
    }
    return msg;
  }

  function submitPreview(): void {
    if (previewPrompts >= MAX_PROMPTS) return;
    if (!draft.trim()) {
      previewSubmitNote = "Type a question first.";
    } else {
      previewPrompts += 1;
      previewSubmitNote =
        "AI is not configured — this is a preview of the Ask interface. No answer was sent.";
    }
    focusComposer = true;
    render();
  }

  function renderPreview(page: HTMLElement): void {
    const layout = el("div", { class: "ask-layout ai-preview" });
    const scroll = el("div", {
      class: "ask-scroll ai-preview-scroll",
      role: "log",
      "aria-live": "polite",
      "aria-label": "Example conversation",
    });
    scroll.appendChild(
      el(
        "section",
        { class: "card ai-preview-banner", role: "status" },
        el(
          "div",
          { class: "ai-preview-banner-head" },
          el("span", { class: "badge active-badge ai-preview-badge" }, "Preview"),
          el("h2", { class: "ai-preview-title" }, "AI preview — not configured yet"),
        ),
        el(
          "p",
          { class: "ai-preview-explainer" },
          "Ask will answer questions about work items and imported company context with cited sources once a local AI model is configured.",
        ),
      ),
    );

    if (itemId) {
      scroll.appendChild(
        el(
          "div",
          { class: "ask-context-chip ai-preview-context" },
          el("span", null, "About this item (preview)"),
          el(
            "a",
            { href: `#/work/${encodeURIComponent(itemId)}` },
            "Open item",
          ),
          el("a", { href: "#/ask" }, "Clear"),
        ),
      );
    }

    scroll.appendChild(
      el(
        "section",
        { class: "card ai-preview-example", "aria-label": "Example conversation" },
        el(
          "div",
          { class: "ai-preview-section-head" },
          el("h2", { class: "ai-preview-section-title" }, "Example conversation"),
          el("span", { class: "badge paused-badge" }, "Example only"),
        ),
        el(
          "p",
          { class: "muted small ai-preview-section-sub" },
          "Mock questions and answers to show the layout. No live AI is used and no records change.",
        ),
        el(
          "div",
          { class: "ask-thread ai-preview-turns" },
          previewBubble("user", DEFAULT_QUESTION),
          previewBubble(
            "assistant",
            "You can ask what's mine or overdue this week, what's blocked, what was decided about a topic, or which items still need photos, fields or sign-off. Right now: 3 open items are yours, 1 is overdue, and 1 is waiting on sign-off.",
            [
              "Replace pump seal",
              "Monthly safety walk",
              "Boiler pump repair decision",
            ],
          ),
          previewBubble("user", "Show only what is blocked."),
          previewBubble(
            "assistant",
            "1 item is blocked: Replace pump seal — waiting on parts since 11 Dec.",
            ["Replace pump seal"],
          ),
        ),
      ),
    );

    const previewAtLimit = previewPrompts >= MAX_PROMPTS;
    const input = el("textarea", {
      class: "textarea ask-input",
      id: "ask-input",
      rows: 2,
      placeholder: "Ask a question about work or company context…",
      "aria-label": "Ask a question",
      value: draft,
      disabled: previewAtLimit,
      oninput: (event: Event) => {
        draft = (event.target as HTMLTextAreaElement).value;
      },
      onkeydown: (event: Event) => {
        const keyEvent = event as KeyboardEvent;
        if (keyEvent.key === "Enter" && !keyEvent.shiftKey && !keyEvent.isComposing) {
          keyEvent.preventDefault();
          submitPreview();
        }
      },
    });
    const composer = el(
      "form",
      {
        class: "card ask-composer-card ai-preview-composer",
        onsubmit: (event: Event) => {
          event.preventDefault();
          submitPreview();
        },
      },
      previewAtLimit
        ? el(
            "div",
            { class: "ask-limit-note", role: "status" },
            el("p", { class: "inline-message inline-warn" }, LIMIT_NOTE),
            el(
              "button",
              {
                class: "btn",
                type: "button",
                onclick: () => newConversation(),
              },
              "New conversation",
            ),
          )
        : null,
      previewSubmitNote
        ? el(
            "p",
            {
              class: "inline-message inline-warn ai-preview-submit-note",
              role: "status",
            },
            previewSubmitNote,
          )
        : null,
      el(
        "div",
        { class: "ask-composer" },
        input,
        el(
          "button",
          {
            class: "btn btn-primary ask-send",
            type: "submit",
            disabled: previewAtLimit,
          },
          "Send",
        ),
      ),
      el(
        "div",
        { class: "ask-composer-footer" },
        el(
          "span",
          { class: "ask-prompt-counter muted small" },
          `${previewPrompts} of ${MAX_PROMPTS} questions`,
        ),
        el(
          "span",
          { class: "muted small ai-preview-composer-note" },
          "Preview only — no AI request is made and no answer was sent. Voice input stays hidden until AI and speech are configured.",
        ),
      ),
    );
    const composerBar = el(
      "div",
      { class: "ask-composer-bar" },
      el("div", { class: "ask-composer-shell" }, composer),
    );
    layout.appendChild(scroll);
    page.appendChild(layout);
    page.appendChild(composerBar);
    container.appendChild(page);
    if (focusComposer) {
      focusComposer = false;
      input.focus();
      const end = input.value.length;
      try {
        input.setSelectionRange(end, end);
      } catch {
        // Ignore selection errors.
      }
    }
  }

  function render(): void {
    clear(container);
    const page = el("div", { class: "page ask-page" });
    page.appendChild(
      el(
        "header",
        { class: "page-header" },
        el("h1", null, "Ask"),
        el("p", { class: "page-sub" }, "Answers from work items and imported company context."),
      ),
    );

    if (!askEnabled) {
      renderPreview(page);
      return;
    }

    const layout = el("div", { class: "ask-layout" });
    if (itemId) {
      layout.appendChild(
        el(
          "div",
          { class: "ask-context-chip" },
          el("span", null, "Asking about this work item"),
          el("a", { href: "#/ask" }, "Clear"),
        ),
      );
    }

    const promptCount = sentPromptCount();
    const atPromptLimit = promptCount >= MAX_PROMPTS;
    const thread = el("div", {
      class: "ask-thread ask-scroll",
      role: "log",
      "aria-live": "polite",
      "aria-label": "Conversation",
    });
    if (messages.length === 0 && !busy && !pendingQuestion) {
      thread.appendChild(
        el(
          "div",
          { class: "card empty-card ask-empty" },
          el("p", { class: "empty-state" }, "Ask about work items, decisions or imported company context."),
          el(
            "button",
            {
              class: "ask-suggestion",
              type: "button",
              onclick: () => {
                void submit(DEFAULT_QUESTION);
              },
            },
            DEFAULT_QUESTION,
          ),
        ),
      );
    }
    for (const message of messages) thread.appendChild(messageNode(message));
    if (pendingQuestion) {
      thread.appendChild(messageNode({ role: "user", content: pendingQuestion }));
      thread.appendChild(
        el(
          "div",
          { class: "ask-msg ask-msg-assistant ask-msg-loading" },
          el("div", { class: "ask-bubble", role: "status" }, "Thinking…"),
        ),
      );
    }
    layout.appendChild(thread);

    const errorSlot = el("div", { class: "form-error-slot", role: "alert" });
    if (error) errorSlot.appendChild(errorBox(error));

    const input = el("textarea", {
      class: "textarea ask-input",
      id: "ask-input",
      rows: 2,
      placeholder: "Ask a question about work or company context…",
      "aria-label": "Ask a question",
      value: draft,
      disabled: busy || atPromptLimit,
      oninput: (event: Event) => {
        draft = (event.target as HTMLTextAreaElement).value;
      },
      onkeydown: (event: Event) => {
        const keyEvent = event as KeyboardEvent;
        if (keyEvent.key === "Enter" && !keyEvent.shiftKey && !keyEvent.isComposing) {
          keyEvent.preventDefault();
          void submit();
        }
      },
    });

    const sendDisabled =
      busy || startingMic || recording || transcribing || atPromptLimit;
    const sendButton = el(
      "button",
      {
        class: "btn btn-primary ask-send",
        type: "submit",
        disabled: sendDisabled,
      },
      busy ? "Sending…" : "Send",
    );

    let micButton: HTMLElement | null = null;
    let cancelButton: HTMLElement | null = null;
    let statusText = "";
    if (sttEnabled) {
      if (startingMic) {
        statusText = "Requesting microphone…";
        micButton = el(
          "button",
          { class: "btn ask-mic", type: "button", disabled: true, "aria-label": "Starting recording" },
          "Starting…",
        );
        cancelButton = el(
          "button",
          {
            class: "btn btn-quiet ask-mic-cancel",
            type: "button",
            "aria-label": "Cancel recording",
            onclick: () => cancelRecording(),
          },
          "Cancel",
        );
      } else if (transcribing) {
        statusText = "Transcribing audio…";
        micButton = el(
          "button",
          { class: "btn ask-mic", type: "button", disabled: true, "aria-label": "Transcribing audio" },
          "Transcribing…",
        );
      } else if (recording) {
        statusText = "Recording… tap Stop to transcribe.";
        micButton = el(
          "button",
          {
            class: "btn btn-warn ask-mic recording",
            type: "button",
            "aria-label": "Stop and transcribe recording",
            onclick: () => stopRecording(),
          },
          "Stop",
        );
        cancelButton = el(
          "button",
          {
            class: "btn btn-quiet ask-mic-cancel",
            type: "button",
            "aria-label": "Cancel recording",
            onclick: () => cancelRecording(),
          },
          "Cancel",
        );
      } else {
        micButton = el(
          "button",
          {
            class: "btn ask-mic",
            type: "button",
            disabled: busy || atPromptLimit,
            "aria-label": "Record voice question",
            title: "Record voice question",
            onclick: () => {
              void startRecording();
            },
          },
          "Mic",
        );
      }
    }

    const form = el(
      "form",
      {
        class: "card ask-composer-card",
        onsubmit: (event: Event) => {
          event.preventDefault();
          void submit();
        },
      },
      atPromptLimit
        ? el(
            "div",
            { class: "ask-limit-note", role: "status" },
            el("p", { class: "inline-message inline-warn" }, LIMIT_NOTE),
            el(
              "button",
              {
                class: "btn",
                type: "button",
                disabled: busy,
                onclick: () => newConversation(),
              },
              "New conversation",
            ),
          )
        : null,
      errorSlot,
      el("div", { class: "ask-composer" }, input, sendButton),
      el(
        "div",
        { class: "ask-composer-footer" },
        micButton,
        cancelButton,
        statusText
          ? el("span", { class: "ask-rec-status muted small", role: "status" }, statusText)
          : null,
        el(
          "span",
          { class: "ask-prompt-counter muted small" },
          `${promptCount} of ${MAX_PROMPTS} questions`,
        ),
        el(
          "span",
          { class: "ask-footnote muted small" },
          "Answers use Work Data records and imported context only.",
        ),
      ),
    );
    const composerBar = el(
      "div",
      { class: "ask-composer-bar" },
      el("div", { class: "ask-composer-shell" }, form),
    );
    page.appendChild(layout);
    page.appendChild(composerBar);
    container.appendChild(page);

    if (shouldScrollThread) {
      shouldScrollThread = false;
      thread.scrollTop = thread.scrollHeight;
      if (typeof requestAnimationFrame === "function") {
        requestAnimationFrame(() => {
          if (thread.isConnected) thread.scrollTop = thread.scrollHeight;
        });
      }
    }

    if (focusComposer && !busy) {
      focusComposer = false;
      input.focus();
      const end = input.value.length;
      try {
        input.setSelectionRange(end, end);
      } catch {
        // Ignore selection errors.
      }
    }
  }

  render();
  if (askEnabled && messages.length === 0) {
    void submit(DEFAULT_QUESTION);
  }
}
