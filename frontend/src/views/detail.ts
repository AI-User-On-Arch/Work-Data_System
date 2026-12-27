import { api, ApiError } from "../api.js";
import { assetBadge, dueChip, stateBadge, tagLink, teamBadge, typeBadge } from "../card.js";
import { clear, el, errorBox } from "../dom.js";
import {
  actionLabel,
  dueInfo,
  eventDetailLines,
  formatDate,
  formatDateTime,
  priorityLabel,
  todayStr,
} from "../format.js";
import { activeTeams, loadAssets, loadTeams, peopleMap, state } from "../state.js";
import type { ChecklistStep, FieldDef, FieldValue, ItemComment, ItemField, ItemPart, WorkItem } from "../types.js";
import { currentUserOps, enqueueOfflineOp, type OfflineOp } from "../offlineQueue.js";
import { fieldControl, passRangeText } from "./fieldControls.js";
import { mergeTags, parseTagInput, validateTags } from "../tags.js";
import { photoGrid, photosCard } from "./photos.js";

const QUEUEABLE_TRANSITIONS = new Set(["start", "block", "resume", "complete"]);
let detailEventCleanup: (() => void) | null = null;

function isOfflineNow(): boolean {
  return navigator.onLine === false;
}

function queuedStatusText(op: OfflineOp): string {
  if (op.status === "failed") return `Failed to send: ${op.error || "rejected"}`;
  if (op.status === "sending") return "Sending…";
  return "Queued — will send when online";
}

function transitionQueueLabel(action: string): string {
  if (action === "start") return "Start work";
  if (action === "block") return "Block work";
  if (action === "resume") return "Resume work";
  if (action === "complete") return "Complete work";
  return action;
}

interface CardErrors {
  checklist: string;
  actions: string;
  assign: string;
  fields: string;
  parts: string;
  proof: string;
}

interface PartProposalDraft {
  key: number;
  title: string;
  owner_id: string;
  note: string;
  status: "idle" | "creating" | "created" | "failed";
  error: string;
  created_id: string;
}

interface PartProposalRaw {
  title?: unknown;
  suggested_owner_person_id?: unknown;
  suggested_owner_name?: unknown;
  note?: unknown;
}

interface PartProposalResponse {
  item_id?: string;
  parts?: unknown;
  proposal?: unknown;
  model?: string;
}

interface BulkPartRow {
  key: number;
  title: string;
  owner_id: string;
  due_on: string;
  error: string;
}

interface BulkPartsResponse {
  items?: unknown;
  parts?: unknown;
  created?: unknown;
  results?: unknown;
}

const BULK_PARTS_MAX = 20;

function partIsOverdue(part: ItemPart, today: string): boolean {
  if (part.state === "done" || part.state === "cancelled") return false;
  return dueInfo(part.due_on ?? null, today).tone === "overdue";
}

function partsOverdueCount(current: WorkItem): number {
  if (typeof current.parts_overdue === "number") return current.parts_overdue;
  const today = todayStr();
  return (current.parts ?? []).filter((part) => partIsOverdue(part, today)).length;
}

function partsRollupOverdue(current: WorkItem): boolean {
  if (typeof current.rollup_overdue === "boolean") return current.rollup_overdue;
  return partsOverdueCount(current) > 0;
}

function proposalErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 503) return err.message || "AI is not configured.";
    if (err.status === 429) {
      return err.message || "Too many AI proposals — wait a minute and try again.";
    }
    if (err.status === 504) return err.message || "AI request timed out. Try again.";
    if (err.status === 502) return err.message || "AI is not available right now. Try again.";
  }
  return err instanceof Error && err.message ? err.message : String(err);
}

const LIST_ORIGIN_KEY = "workdata.listOrigin";

function listBackTarget(): { href: string; label: string; buttonLabel: string } {
  try {
    const raw = window.sessionStorage.getItem(LIST_ORIGIN_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as { hash?: unknown };
      if (typeof parsed.hash === "string") {
        const hash = parsed.hash;
        if (hash === "#/" || hash.startsWith("#/?")) {
          return { href: hash, label: "← Now", buttonLabel: "Back to Now" };
        }
        if (hash === "#/work" || hash.startsWith("#/work?")) {
          return { href: hash, label: "← All work", buttonLabel: "Back to All work" };
        }
      }
    }
  } catch {
    // Fall through to the default All work target.
  }
  return { href: "#/work", label: "← All work", buttonLabel: "Back to All work" };
}

function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const text = raw.trim();
  if (!text) return null;
  try {
    const url = new URL(text);
    if (url.protocol === "http:" || url.protocol === "https:") return text;
  } catch {
    // Not an absolute URL.
  }
  return null;
}

function handoffKindLabel(kind: string | null | undefined): string {
  if (kind === "decision") return "From a decision";
  if (kind === "commitment") return "From a commitment";
  return kind ? `From ${kind}` : "From";
}

function whyThisWorkCard(current: WorkItem): HTMLElement | null {
  if (!current.source_id) return null;
  const card = el(
    "section",
    { class: "card why-card" },
    el("h2", { class: "why-card-title" }, "Why this work"),
  );
  const context = (current.context_snapshot ?? "").trim();
  card.appendChild(
    context
      ? el("p", { class: "why-context" }, context)
      : el("p", { class: "why-context muted" }, "No context recorded"),
  );
  const sourceTitle = (current.source_title ?? "").trim();
  card.appendChild(
    el(
      "div",
      { class: "why-origin" },
      el("span", { class: "why-kind-chip" }, handoffKindLabel(current.source_kind)),
      sourceTitle ? el("span", { class: "why-source-title" }, sourceTitle) : null,
    ),
  );
  const decidedParts: string[] = [];
  const decidedBy = (current.decided_by ?? "").trim();
  if (decidedBy) decidedParts.push(`Decided by ${decidedBy}`);
  if (current.decided_at) {
    const decidedOn = formatDate(current.decided_at);
    decidedParts.push(decidedParts.length ? decidedOn : `Decided ${decidedOn}`);
  }
  if (decidedParts.length) {
    card.appendChild(
      el("p", { class: "why-decided muted" }, decidedParts.join(" · ")),
    );
  }
  const href = safeHttpUrl(current.source_url);
  if (href) {
    card.appendChild(
      el(
        "a",
        {
          class: "btn why-link",
          href,
          target: "_blank",
          rel: "noopener noreferrer",
        },
        "View in Company Integration",
      ),
    );
  }
  card.appendChild(
    el(
      "p",
      { class: "why-foot muted" },
      "A snapshot from handoff — the full record stays in Company Integration.",
    ),
  );
  return card;
}

function normalizeFieldInput(def: FieldDef, raw: FieldValue | undefined): FieldValue {
  if (raw === null || raw === undefined) return null;
  if (def.kind === "number") {
    if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
    const text = String(raw).trim();
    if (text === "") return null;
    const num = Number(text);
    return Number.isFinite(num) ? num : null;
  }
  if (def.kind === "text" || def.kind === "textarea") {
    const text = String(raw).trim();
    return text === "" ? null : text;
  }
  const text = String(raw);
  return text === "" ? null : text;
}

function numberOutOfRange(def: FieldDef, value: FieldValue): boolean {
  if (def.kind !== "number" || typeof value !== "number") return false;
  return (def.min != null && value < def.min) || (def.max != null && value > def.max);
}

function fieldValueText(def: FieldDef, value: FieldValue): string {
  if (value === null || value === undefined) return "";
  if (def.kind === "number" && def.unit) return `${value} ${def.unit}`;
  return String(value);
}

function fieldHintText(def: FieldDef): string {
  if (def.kind === "number") return passRangeText(def);
  if (def.kind === "select" && def.options?.length) return `Options: ${def.options.join(", ")}`;
  return "";
}

export function renderDetail(container: HTMLElement, itemId: string): void {
  let item: WorkItem | null = null;
  let loading = true;
  let loadError = "";
  let notFound = false;
  let busy = false;
  let togglingStepId: string | null = null;
  const errors: CardErrors = {
    checklist: "",
    actions: "",
    assign: "",
    fields: "",
    parts: "",
    proof: "",
  };
  const drafts = { proof: "", block: "", cancel: "" };
  const partDraft = { title: "", owner_id: "", due_on: "", type_id: "" };
  let partsBusy = false;
  let bulkOpen = false;
  let bulkRows: BulkPartRow[] = [];
  let bulkKey = 0;
  let bulkBusy = false;
  let bulkError = "";
  let bulkMessage = "";
  let proposalOpen = false;
  let proposing = false;
  let proposalError = "";
  let proposalMessage = "";
  let proposalDrafts: PartProposalDraft[] = [];
  let proposalKey = 0;
  let creatingProposal = false;
  let signoffNote = "";
  let verifying = false;
  let tagsDraft = "";
  let tagsBusy = false;
  let tagsError = "";
  let tagSuggestions: string[] = [];
  let archiving = false;
  let archiveError = "";
  let fieldDrafts: Record<string, FieldValue> | null = null;
  let requestId = 0;
  let focusHandled = false;
  let openPhotoForm: ((stepId?: string | null) => void) | null = null;
  let comments: ItemComment[] | null = null;
  let commentsLoading = true;
  let commentsError = "";
  let commentDraft = "";
  let commentBusy = false;
  let deletingCommentId: string | null = null;
  let commentsRequestId = 0;

  detailEventCleanup?.();
  const detailRouteActive = (): boolean => {
    const raw = window.location.hash.replace(/^#/, "");
    const path = raw.split("?")[0] || "/";
    const parts = path.split("/").filter((part) => part.length > 0);
    return (
      parts.length === 2 &&
      parts[0] === "work" &&
      decodeURIComponent(parts[1]) === itemId
    );
  };
  const queuedOpsForItem = (): OfflineOp[] =>
    currentUserOps().filter((op) => op.item_id === itemId);
  const onQueueChange = (): void => {
    if (detailRouteActive()) render();
  };
  const onItemSynced = (event: Event): void => {
    const detail = (event as CustomEvent<{ itemId?: string }>).detail;
    if (detailRouteActive() && detail && detail.itemId === itemId) void load();
  };
  const onConnectivity = (): void => {
    if (detailRouteActive()) render();
  };
  window.addEventListener("workdata:queue-change", onQueueChange);
  window.addEventListener("workdata:item-synced", onItemSynced);
  window.addEventListener("online", onConnectivity);
  window.addEventListener("offline", onConnectivity);
  detailEventCleanup = () => {
    window.removeEventListener("workdata:queue-change", onQueueChange);
    window.removeEventListener("workdata:item-synced", onItemSynced);
    window.removeEventListener("online", onConnectivity);
    window.removeEventListener("offline", onConnectivity);
  };

  function optimisticStep(stepId: string, done: boolean): void {
    if (!item) return;
    const steps = item.steps ?? [];
    const target = steps.find((step) => step.id === stepId);
    if (target) target.done = done;
    item.steps_done = steps.filter((step) => step.done).length;
  }

  function optimisticTransition(action: string, extras: Record<string, unknown>): void {
    if (!item) return;
    if (action === "start") {
      item.state = "in_progress";
      item.started_at = new Date().toISOString();
    } else if (action === "resume") {
      item.state = "in_progress";
      item.blocked_reason = "";
    } else if (action === "block") {
      item.state = "blocked";
      item.blocked_reason = String(extras.reason ?? "");
    } else if (action === "complete") {
      item.state = "done";
      item.proof_note = String(extras.proof_note ?? "");
      item.completed_at = new Date().toISOString();
      if (item.require_signoff && !item.verified_at) item.unverified = true;
    }
  }

  function applyHashFocus(): void {
    if (focusHandled) return;
    const raw = window.location.hash.replace(/^#/, "");
    const qIndex = raw.indexOf("?");
    if (qIndex < 0) return;
    const params = new URLSearchParams(raw.slice(qIndex + 1));
    if (params.get("focus") !== "photos") return;
    const target = container.querySelector<HTMLElement>(".photos-card");
    if (!target) return;
    focusHandled = true;
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    const heading = target.querySelector<HTMLElement>("h2");
    if (heading) {
      heading.setAttribute("tabindex", "-1");
      heading.focus({ preventScroll: true });
    }
  }

  function render(): void {
    clear(container);
    openPhotoForm = null;
    const page = el("div", { class: "page" });
    const back = listBackTarget();

    if (notFound) {
      page.appendChild(
        el(
          "header",
          { class: "page-header" },
          el("a", { class: "back-link", href: back.href }, back.label),
        ),
      );
      page.appendChild(
        el(
          "div",
          { class: "card not-found" },
          el("h1", null, "Work item not found"),
          el(
            "p",
            { class: "muted" },
            "No work item with id ",
            el("span", { class: "mono" }, itemId),
            " was found. It may have been removed, the link may be invalid, or you may not have access to it.",
          ),
          el("a", { class: "btn btn-primary", href: back.href }, back.buttonLabel),
        ),
      );
      container.appendChild(page);
      return;
    }

    if (loading && !item) {
      page.appendChild(
        el(
          "header",
          { class: "page-header" },
          el("a", { class: "back-link", href: back.href }, back.label),
        ),
      );
      page.appendChild(el("div", { class: "card loading-card" }, "Loading work item…"));
      container.appendChild(page);
      return;
    }

    if (loadError && !item) {
      page.appendChild(
        el(
          "header",
          { class: "page-header" },
          el("a", { class: "back-link", href: back.href }, back.label),
        ),
      );
      page.appendChild(el("div", { class: "card" }, errorBox(loadError)));
      container.appendChild(page);
      return;
    }

    if (!item) return;
    const current = item;

    page.appendChild(
      el(
        "header",
        { class: "detail-header" },
        el("a", { class: "back-link", href: back.href }, back.label),
        el(
          "div",
          { class: "detail-badges" },
          typeBadge(current.type_name),
          stateBadge(current.state),
          (() => {
            const overdueCount = partsOverdueCount(current);
            const rollupOverdue = partsRollupOverdue(current);
            if (!rollupOverdue && overdueCount === 0) return null;
            return el(
              "span",
              {
                class: "badge part-overdue-badge",
                title:
                  overdueCount > 0
                    ? `${overdueCount} part${overdueCount === 1 ? "" : "s"} overdue`
                    : "Parts overdue",
              },
              overdueCount > 0
                ? `Overdue · ${overdueCount} part${overdueCount === 1 ? "" : "s"}`
                : "Overdue",
            );
          })(),
          el("span", { class: "badge priority-badge" }, `${priorityLabel(current.priority)} priority`),
          current.team_name ? teamBadge(current.team_name) : null,
          current.asset_name || current.asset_path
            ? current.asset_id
              ? el(
                  "a",
                  {
                    class: "asset-chip-link",
                    href: `#/work?asset_id=${encodeURIComponent(current.asset_id)}`,
                    title: current.asset_path
                      ? `Asset: ${current.asset_path}`
                      : "Asset",
                  },
                  assetBadge(
                    current.asset_name || current.asset_path || "Asset",
                    current.asset_path,
                  ),
                )
              : assetBadge(
                  current.asset_name || current.asset_path || "Asset",
                  current.asset_path,
                )
            : null,
          current.verified_at
            ? el("span", { class: "badge verified-badge" }, "Verified")
            : needsSignoff(current)
              ? el("span", { class: "badge unverified-badge" }, "Unverified")
              : null,
          current.archived_at
            ? el("span", { class: "badge archive-badge" }, "Archived")
            : null,
          queuedOpsForItem().length > 0
            ? el("span", { class: "badge queued-badge" }, `Queued (${queuedOpsForItem().length})`)
            : null,
        ),
        el("h1", null, current.title),
        current.subject ? el("p", { class: "detail-subject" }, current.subject) : null,
        current.archived_at
          ? el(
              "p",
              { class: "archived-note muted small" },
              `Archived ${formatDateTime(current.archived_at)}`,
            )
          : null,
        el(
          "a",
          {
            class: "btn btn-ghost ask-about-link",
            href: `#/ask?item_id=${encodeURIComponent(current.id)}`,
          },
          "Ask about this",
        ),
      ),
    );

    if (loadError) page.appendChild(el("div", { class: "card" }, errorBox(loadError)));

    const columns = el(
      "div",
      { class: "detail-columns" },
      el(
        "div",
        { class: "detail-main" },
        checklistCard(current),
        partsCard(current),
        photosCard({
          item: current,
          onChanged: () => load(),
          onReady: (open) => {
            openPhotoForm = open;
          },
        }),
        current.state === "done" ? proofCard(current) : null,
        detailsCard(current),
        fieldsCard(current),
        commentsCard(),
        historyCard(current),
      ),
      el(
        "div",
        { class: "detail-side" },
        whyThisWorkCard(current),
        actionsCard(current),
        assignmentCard(current),
        current.recurrence_id
          ? el(
              "p",
              { class: "recurrence-note muted" },
              "Created by a recurring rule · ",
              el("a", { href: "#/schedule" }, "View schedule"),
            )
          : null,
      ),
    );
    page.appendChild(columns);
    container.appendChild(page);
    applyHashFocus();
  }

  function checklistCard(current: WorkItem): HTMLElement {
    const steps = current.steps ?? [];
    const readOnly = state.user?.role === "viewer";
    const locked = current.state === "done" || current.state === "cancelled";
    const card = el(
      "section",
      { class: "card checklist-card" },
      el(
        "div",
        { class: "card-head" },
        el("h2", null, "Checklist"),
        el("span", { class: "progress-text" }, `${current.steps_done}/${current.steps_total} done`),
      ),
    );
    if (errors.checklist) card.appendChild(errorBox(errors.checklist));
    if (locked) card.appendChild(el("p", { class: "card-note" }, "Reopen to edit checklist"));
    if (steps.length === 0) {
      card.appendChild(el("p", { class: "muted" }, "No checklist steps for this item."));
      return card;
    }
    const role = state.user?.role;
    const canAddPhoto = !locked && (role === "member" || role === "admin" || role === "manager");
    const allPhotos = current.attachments ?? [];
    card.appendChild(
      el(
        "ul",
        { class: "step-list" },
        steps.map((step: ChecklistStep) => {
          const disabled = locked || busy || togglingStepId !== null || readOnly;
          const checkbox = el("input", {
            type: "checkbox",
            class: "step-checkbox",
            checked: step.done,
            disabled,
            "aria-label": step.label,
            onchange: () => void toggleStep(step),
          });
          const stepPhotos = allPhotos.filter((att) => att.step_id === step.id);
          const row = el(
            "li",
            { class: `step-row${step.done ? " step-done" : ""}` },
            el(
              "div",
              { class: "step-main" },
              el(
                "label",
                { class: "step-label" },
                checkbox,
                el("span", { class: "step-text" }, step.label),
              ),
              step.done && step.done_by_name
                ? el("span", { class: "step-by muted small" }, `by ${step.done_by_name}`)
                : null,
              (() => {
                const queuedStepOps = queuedOpsForItem().filter(
                  (op) => op.type === "step" && op.payload.step_id === step.id,
                );
                const latest = queuedStepOps[queuedStepOps.length - 1];
                if (!latest) return null;
                return el(
                  "span",
                  {
                    class: `step-queued${latest.status === "failed" ? " queued-failed" : ""}`,
                  },
                  queuedStatusText(latest),
                );
              })(),
            ),
          );
          if (stepPhotos.length > 0 || canAddPhoto) {
            const media = el("div", { class: "step-photos" });
            if (stepPhotos.length > 0) {
              media.appendChild(photoGrid(stepPhotos, { steps }));
            }
            if (canAddPhoto) {
              media.appendChild(
                el(
                  "button",
                  {
                    type: "button",
                    class: "btn btn-quiet step-photo-add",
                    "aria-label": `Add photo for step: ${step.label}`,
                    onclick: () => openPhotoForm?.(step.id),
                  },
                  "Add photo",
                ),
              );
            }
            row.appendChild(media);
          }
          return row;
        }),
      ),
    );
    return card;
  }

  function completerLabel(current: WorkItem): string {
    const named = current.completed_by_name?.trim();
    if (named) return named;
    const completedEvent = (current.events ?? [])
      .filter((event) => event.action === "completed")
      .sort((a, b) => b.seq - a.seq)[0];
    const eventLabel = completedEvent?.actor_label?.trim();
    if (eventLabel) return eventLabel;
    if (current.completed_by) {
      const person = peopleMap().get(current.completed_by);
      if (person?.name) return person.name;
      const user = state.user;
      if (user && user.id === current.completed_by) return user.name;
      return "a user";
    }
    return "System";
  }

  function needsSignoff(current: WorkItem): boolean {
    if (current.verified_at) return false;
    if (current.state !== "done") return false;
    return current.unverified === true || current.require_signoff === true;
  }

  function canVerify(current: WorkItem): boolean {
    const role = state.user?.role ?? "";
    if (role === "admin" || role === "manager") return true;
    if (role !== "member") return false;
    if (!current.team_id) return false;
    const team = state.teams.find((entry) => entry.id === current.team_id);
    if (!team || !team.lead_id) return false;
    const personId = state.user?.person_id ?? "";
    if (!personId || personId !== team.lead_id) return false;
    return state.people.some((person) => person.id === team.lead_id);
  }

  async function verifyItem(current: WorkItem): Promise<void> {
    if (verifying || busy) return;
    if (isOfflineNow()) {
      errors.proof = "Sign-off needs a connection. Try again when online.";
      render();
      return;
    }
    verifying = true;
    errors.proof = "";
    render();
    try {
      const payload: Record<string, unknown> = {};
      const note = signoffNote.trim();
      if (note) payload.note = note;
      const updated = await api<WorkItem>(
        "POST",
        `/api/items/${encodeURIComponent(current.id)}/verify`,
        payload,
      );
      item = updated;
      signoffNote = "";
      errors.proof = "";
    } catch (err) {
      if (err instanceof ApiError && err.status === 0) {
        errors.proof = "Sign-off needs a connection. Try again when online.";
      } else {
        errors.proof = err instanceof Error ? err.message : String(err);
      }
      if (err instanceof ApiError && (err.status === 403 || err.status === 409)) {
        void load();
      }
    } finally {
      verifying = false;
      render();
    }
  }

  function proofCard(current: WorkItem): HTMLElement {
    const card = el(
      "section",
      { class: "card proof-card" },
      el("h2", null, "Proof of completion"),
      current.proof_note
        ? el("p", { class: "proof-note" }, current.proof_note)
        : el("p", { class: "muted" }, "No proof note recorded."),
      el(
        "p",
        { class: "muted small" },
        `Completed by ${completerLabel(current)} · ${formatDateTime(current.completed_at)}`,
      ),
    );
    if (errors.proof) card.appendChild(errorBox(errors.proof));
    if (current.verified_at) {
      card.appendChild(
        el(
          "div",
          { class: "signoff-block signoff-verified", role: "status" },
          el("span", { class: "badge verified-badge" }, "Verified"),
          el(
            "p",
            { class: "signoff-line" },
            `Verified by ${current.verified_by_name || "verifier"} · ${formatDateTime(current.verified_at)}`,
          ),
        ),
      );
    } else if (needsSignoff(current)) {
      card.appendChild(
        el(
          "div",
          { class: "signoff-block signoff-unverified" },
          el("span", { class: "badge unverified-badge" }, "Unverified"),
          el(
            "p",
            { class: "signoff-line muted small" },
            "This item requires sign-off before it is verified.",
          ),
        ),
      );
      if (canVerify(current)) {
        const noteInput = el("textarea", {
          class: "textarea signoff-note",
          rows: 2,
          placeholder: "Sign-off note (optional)",
          "aria-label": "Sign-off note",
          value: signoffNote,
          disabled: verifying || busy,
          oninput: (event: Event) => {
            signoffNote = (event.target as HTMLTextAreaElement).value;
          },
        });
        const submit = el(
          "button",
          {
            class: "btn btn-primary signoff-btn",
            type: "submit",
            disabled: verifying || busy,
          },
          verifying ? "Signing off…" : "Sign off",
        );
        card.appendChild(
          el(
            "form",
            {
              class: "signoff-form",
              onsubmit: (event: Event) => {
                event.preventDefault();
                void verifyItem(current);
              },
            },
            noteInput,
            el("div", { class: "signoff-actions" }, submit),
          ),
        );
      }
    }
    return card;
  }

  async function patchTags(next: string[]): Promise<void> {
    if (tagsBusy) return;
    const clean = mergeTags([], next);
    const err = validateTags(clean);
    if (err) {
      tagsError = err;
      render();
      return;
    }
    tagsBusy = true;
    tagsError = "";
    render();
    try {
      const updated = await api<WorkItem>(
        "PATCH",
        `/api/items/${encodeURIComponent(itemId)}`,
        { tags: clean },
      );
      item = updated;
      tagsDraft = "";
      for (const name of clean) {
        if (!tagSuggestions.includes(name)) tagSuggestions.push(name);
      }
      tagSuggestions.sort();
    } catch (e) {
      tagsError = e instanceof Error ? e.message : String(e);
    } finally {
      tagsBusy = false;
      render();
    }
  }

  async function loadTagSuggestions(): Promise<void> {
    try {
      const data = await api<{ tags?: { name: string }[] }>("GET", "/api/tags");
      tagSuggestions = (data?.tags ?? [])
        .map((tag) => tag.name)
        .filter((name) => typeof name === "string" && name.length > 0)
        .sort();
    } catch {
      // Suggestions are best-effort.
    }
  }

  function renderTagBlock(current: WorkItem): HTMLElement {
    const tags = current.tags ?? [];
    const names = tags.map((tag) => tag.name);
    const role = state.user?.role ?? "";
    const canEditTags = role === "member" || role === "admin" || role === "manager";
    const block = el(
      "div",
      { class: "detail-tags-block" },
      el("div", { class: "field-label" }, "Tags"),
    );
    if (tags.length > 0) {
      block.appendChild(
        el(
          "div",
          { class: "tag-list" },
          tags.map((tag) =>
            el(
              "span",
              { class: "tag-item" },
              tagLink(tag.name),
              canEditTags
                ? el(
                    "button",
                    {
                      class: "tag-remove",
                      type: "button",
                      disabled: tagsBusy,
                      "aria-label": `Remove tag ${tag.name}`,
                      onclick: () => {
                        void patchTags(names.filter((name) => name !== tag.name));
                      },
                    },
                    "×",
                  )
                : null,
            ),
          ),
        ),
      );
    } else {
      block.appendChild(el("p", { class: "muted small tag-empty" }, "No tags."));
    }
    if (tagsError) block.appendChild(errorBox(tagsError));
    if (canEditTags) {
      const input = el("input", {
        class: "input",
        id: "detail-tags-input",
        type: "text",
        maxLength: 300,
        placeholder: "Add tags (comma-separated)",
        value: tagsDraft,
        disabled: tagsBusy,
        oninput: (event: Event) => {
          tagsDraft = (event.target as HTMLInputElement).value;
        },
      });
      block.appendChild(
        el(
          "form",
          {
            class: "tag-add-form",
            onsubmit: (event: Event) => {
              event.preventDefault();
              const additions = parseTagInput(tagsDraft);
              if (additions.length === 0) {
                tagsError = "Enter at least one tag.";
                render();
                return;
              }
              const merged = mergeTags(names, additions);
              const err = validateTags(merged);
              if (err) {
                tagsError = err;
                render();
                return;
              }
              void patchTags(merged);
            },
          },
          el("label", { class: "field-label", for: "detail-tags-input" }, "Add tags"),
          input,
          el(
            "div",
            { class: "tag-add-actions" },
            el(
              "button",
              { class: "btn btn-quiet tag-add-btn", type: "submit", disabled: tagsBusy },
              tagsBusy ? "Saving…" : "Add tags",
            ),
          ),
        ),
      );
      const suggestions = tagSuggestions
        .filter((name) => !names.includes(name))
        .slice(0, 12);
      if (suggestions.length > 0) {
        block.appendChild(
          el(
            "div",
            { class: "tag-suggestions" },
            el("span", { class: "muted small" }, "Suggestions:"),
            suggestions.map((name) =>
              el(
                "button",
                {
                  class: "tag-chip tag-suggestion",
                  type: "button",
                  disabled: tagsBusy,
                  onclick: () => {
                    void patchTags(mergeTags(names, [name]));
                  },
                },
                `+ ${name}`,
              ),
            ),
          ),
        );
      }
    }
    return block;
  }

  function detailsCard(current: WorkItem): HTMLElement {
    const card = el(
      "section",
      { class: "card details-card" },
      el("h2", null, "Details"),
      current.details
        ? el("p", { class: "details-text" }, current.details)
        : el("p", { class: "muted" }, "No details"),
    );
    card.appendChild(renderTagBlock(current));
    return card;
  }

  function fieldIssue(def: ItemField, raw: FieldValue | undefined): HTMLElement | null {
    const value = normalizeFieldInput(def, raw);
    if (value === null) {
      if (def.required) {
        return el("p", { class: "field-status-line muted small" }, "Required — not filled");
      }
      return null;
    }
    if (numberOutOfRange(def, value)) {
      const range = passRangeText(def);
      return el(
        "p",
        { class: "field-status-line" },
        el("span", { class: "badge field-out-of-range" }, "Out of range"),
        range ? el("span", { class: "muted small" }, range) : null,
      );
    }
    return null;
  }

  function readOnlyFieldRow(def: ItemField): HTMLElement {
    const value = normalizeFieldInput(def, def.value);
    const hint = fieldHintText(def);
    const out = value !== null && numberOutOfRange(def, value);
    const valueEl =
      value === null
        ? el("span", { class: "muted" }, def.required ? "Required — not filled" : "Not set")
        : el("span", { class: "field-value" }, fieldValueText(def, value));
    return el(
      "div",
      { class: "field-detail", dataset: { fieldKey: def.key } },
      el(
        "div",
        { class: "field-detail-head" },
        el(
          "span",
          { class: "field-label" },
          def.label,
          def.required ? el("span", { class: "req", title: "required" }, " *") : null,
        ),
        valueEl,
        out
          ? el(
              "span",
              {
                class: "badge field-out-of-range",
                title: passRangeText(def) ? `Pass range: ${passRangeText(def)}` : "Out of range",
              },
              "Out of range",
            )
          : null,
      ),
      hint ? el("p", { class: "muted small field-hint" }, hint) : null,
    );
  }

  function fieldChanges(defs: ItemField[]): Record<string, FieldValue> {
    const changes: Record<string, FieldValue> = {};
    const current = fieldDrafts ?? {};
    for (const def of defs) {
      const next = normalizeFieldInput(def, current[def.key]);
      const prev = normalizeFieldInput(def, def.value);
      if (next !== prev) changes[def.key] = next;
    }
    return changes;
  }

  function fieldsCard(current: WorkItem): HTMLElement | null {
    const fields = current.fields ?? [];
    if (fields.length === 0) return null;

    const closed = current.state === "done" || current.state === "cancelled";
    const readOnly = closed || state.user?.role === "viewer";
    const card = el(
      "section",
      { class: "card fields-card" },
      el("h2", { class: "field-card-title" }, "Fields"),
    );
    if (errors.fields) card.appendChild(errorBox(errors.fields));

    if (readOnly) {
      if (closed) card.appendChild(el("p", { class: "card-note" }, "Reopen to change fields"));
      for (const def of fields) card.appendChild(readOnlyFieldRow(def));
      return card;
    }

    const draftsRef: Record<string, FieldValue> = fieldDrafts ?? {};
    if (fieldDrafts === null) {
      for (const def of fields) draftsRef[def.key] = normalizeFieldInput(def, def.value);
      fieldDrafts = draftsRef;
    }

    const saveBtn = el(
      "button",
      {
        class: "btn btn-primary",
        type: "button",
        disabled: true,
        onclick: () => void saveFields(current),
      },
      "Save fields",
    );
    const syncSave = (): void => {
      const dirty = Object.keys(fieldChanges(fields)).length > 0;
      saveBtn.disabled = busy || !dirty;
    };

    for (const def of fields) {
      const control = fieldControl(def, draftsRef[def.key]);
      const statusSlot = el("div", { class: "field-status" });
      const syncRow = (): void => {
        draftsRef[def.key] = control.getValue();
        clear(statusSlot);
        const issue = fieldIssue(def, draftsRef[def.key]);
        if (issue) statusSlot.appendChild(issue);
        syncSave();
      };
      control.input.addEventListener("input", syncRow);
      control.input.addEventListener("change", syncRow);
      syncRow();
      card.appendChild(
        el(
          "div",
          { class: "field-detail field-detail-edit", dataset: { fieldKey: def.key } },
          control.wrap,
          statusSlot,
        ),
      );
    }

    syncSave();
    card.appendChild(el("div", { class: "form-actions fields-actions" }, saveBtn));
    return card;
  }

  async function saveFields(current: WorkItem): Promise<void> {
    if (busy) return;
    const defs = current.fields ?? [];
    const changes = fieldChanges(defs);
    if (Object.keys(changes).length === 0) return;
    busy = true;
    errors.fields = "";
    render();
    try {
      const updated = await api<WorkItem>(
        "PATCH",
        `/api/items/${encodeURIComponent(itemId)}`,
        { field_values: changes },
      );
      item = updated;
      fieldDrafts = null;
      errors.fields = "";
    } catch (err) {
      errors.fields = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
      render();
    }
  }

  async function loadComments(): Promise<void> {
    const id = ++commentsRequestId;
    commentsLoading = true;
    commentsError = "";
    if (!comments) render();
    try {
      const data = await api<{ comments?: ItemComment[] } | ItemComment[]>(
        "GET",
        `/api/items/${encodeURIComponent(itemId)}/comments`,
      );
      if (id !== commentsRequestId) return;
      const list = Array.isArray(data)
        ? data
        : data && Array.isArray(data.comments)
          ? data.comments
          : [];
      comments = list
        .slice()
        .sort(
          (a, b) =>
            (a.created_at || "").localeCompare(b.created_at || "") ||
            a.id.localeCompare(b.id),
        );
    } catch (err) {
      if (id !== commentsRequestId) return;
      commentsError = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === commentsRequestId) {
        commentsLoading = false;
        render();
      }
    }
  }

  function canDeleteComment(comment: ItemComment): boolean {
    const role = state.user?.role ?? "";
    if (role === "admin" || role === "manager") return true;
    const userId = state.user?.id ?? "";
    return Boolean(userId && comment.author_id && comment.author_id === userId);
  }

  async function postComment(): Promise<void> {
    if (commentBusy || deletingCommentId) return;
    const body = commentDraft.trim();
    if (!body) {
      commentsError = "Comment cannot be empty.";
      render();
      return;
    }
    if (body.length > 2000) {
      commentsError = "Comment must be 2000 characters or fewer.";
      render();
      return;
    }
    commentBusy = true;
    commentsError = "";
    render();
    try {
      const result = await api<{ comment?: ItemComment }>(
        "POST",
        `/api/items/${encodeURIComponent(itemId)}/comments`,
        { body },
      );
      if (result?.comment) comments = [...(comments ?? []), result.comment];
      commentDraft = "";
      commentBusy = false;
      render();
      await loadComments();
    } catch (err) {
      commentBusy = false;
      commentsError = err instanceof Error ? err.message : String(err);
      render();
    }
  }

  async function deleteComment(comment: ItemComment): Promise<void> {
    if (commentBusy || deletingCommentId) return;
    if (!window.confirm("Delete this comment?")) return;
    deletingCommentId = comment.id;
    commentsError = "";
    render();
    try {
      await api<unknown>(
        "DELETE",
        `/api/items/${encodeURIComponent(itemId)}/comments/${encodeURIComponent(comment.id)}`,
      );
      deletingCommentId = null;
      if (comments) comments = comments.filter((entry) => entry.id !== comment.id);
      render();
      await loadComments();
    } catch (err) {
      deletingCommentId = null;
      commentsError = err instanceof Error ? err.message : String(err);
      render();
    }
  }

  function commentsCard(): HTMLElement {
    const card = el(
      "section",
      { class: "card comments-card" },
      el("div", { class: "card-head" }, el("h2", null, "Comments")),
    );
    if (commentsError) card.appendChild(errorBox(commentsError));
    if (commentsLoading && comments === null) {
      card.appendChild(el("p", { class: "muted loading-card" }, "Loading comments…"));
    } else if (comments && comments.length > 0) {
      card.appendChild(
        el(
          "ul",
          { class: "comment-list" },
          comments.map((comment) => {
            const deleting = deletingCommentId === comment.id;
            return el(
              "li",
              { class: "comment-row" },
              el(
                "div",
                { class: "comment-head" },
                el("strong", { class: "comment-author" }, comment.author_label || "Unknown"),
                el(
                  "span",
                  { class: "comment-time muted small" },
                  formatDateTime(comment.created_at),
                ),
              ),
              el("p", { class: "comment-body" }, comment.body),
              canDeleteComment(comment)
                ? el(
                    "div",
                    { class: "comment-actions" },
                    el(
                      "button",
                      {
                        class: "btn btn-quiet comment-delete",
                        type: "button",
                        disabled: deleting || commentBusy,
                        "aria-label": `Delete comment by ${comment.author_label || "user"}`,
                        onclick: () => {
                          void deleteComment(comment);
                        },
                      },
                      deleting ? "Deleting…" : "Delete",
                    ),
                  )
                : null,
            );
          }),
        ),
      );
    } else if (!commentsLoading && !commentsError) {
      card.appendChild(el("p", { class: "muted comment-empty" }, "No comments yet."));
    }

    const role = state.user?.role ?? "";
    const canComment = role === "member" || role === "admin" || role === "manager";
    if (canComment) {
      const input = el("textarea", {
        class: "textarea comment-input",
        id: "comment-body",
        rows: 2,
        maxLength: 2000,
        placeholder: "Add a comment…",
        "aria-label": "Comment",
        value: commentDraft,
        disabled: commentBusy || deletingCommentId !== null,
        oninput: (event: Event) => {
          commentDraft = (event.target as HTMLTextAreaElement).value;
        },
      });
      const submit = el(
        "button",
        {
          class: "btn btn-primary comment-post",
          type: "submit",
          disabled: commentBusy || deletingCommentId !== null,
        },
        commentBusy ? "Posting…" : "Post comment",
      );
      card.appendChild(
        el(
          "form",
          {
            class: "comment-composer",
            onsubmit: (event: Event) => {
              event.preventDefault();
              void postComment();
            },
          },
          input,
          el("div", { class: "comment-composer-actions" }, submit),
        ),
      );
    }
    return card;
  }

  function canSplit(current: WorkItem): boolean {
    if (current.parent) return false;
    const role = state.user?.role ?? "";
    if (role === "viewer") return false;
    if (role === "admin" || role === "manager") return true;
    if (role !== "member") return false;
    if (!current.team_id) return false;
    const team = state.teams.find((entry) => entry.id === current.team_id);
    if (!team) return false;
    const personId = state.user?.person_id ?? "";
    if (!personId) return false;
    const hasActiveLead = Boolean(
      team.lead_id && state.people.some((person) => person.id === team.lead_id),
    );
    if (hasActiveLead) return personId === team.lead_id;
    const actor = state.people.find((person) => person.id === personId);
    return Boolean(actor && actor.team_id === current.team_id);
  }

  async function addPart(current: WorkItem): Promise<void> {
    if (partsBusy || bulkBusy || busy) return;
    const title = partDraft.title.trim();
    if (!title) {
      errors.parts = "Part title is required.";
      render();
      return;
    }
    partsBusy = true;
    errors.parts = "";
    render();
    try {
      const payload: {
        title: string;
        owner_id?: string;
        due_on?: string;
        type_id?: string;
      } = { title };
      if (partDraft.owner_id) payload.owner_id = partDraft.owner_id;
      if (partDraft.due_on) payload.due_on = partDraft.due_on;
      const typeId = partDraft.type_id || current.type_id;
      if (typeId) payload.type_id = typeId;
      await api<{ item?: WorkItem }>(
        "POST",
        `/api/items/${encodeURIComponent(itemId)}/parts`,
        payload,
      );
      partDraft.title = "";
      partDraft.owner_id = "";
      partDraft.due_on = "";
      partDraft.type_id = "";
      await load();
    } catch (err) {
      errors.parts = err instanceof Error ? err.message : String(err);
    } finally {
      partsBusy = false;
      render();
    }
  }

  function aiSplitEnabled(): boolean {
    return Boolean(state.config?.ask_enabled);
  }

  function newBulkRow(): BulkPartRow {
    return { key: ++bulkKey, title: "", owner_id: "", due_on: "", error: "" };
  }

  async function addPartsBulk(): Promise<void> {
    if (bulkBusy || partsBusy || bulkBusy || busy || proposing || creatingProposal) return;
    if (bulkRows.length === 0) bulkRows = [newBulkRow()];
    if (bulkRows.length > BULK_PARTS_MAX) {
      bulkError = `Add at most ${BULK_PARTS_MAX} parts at a time.`;
      render();
      return;
    }
    let invalid = false;
    for (const row of bulkRows) {
      row.title = row.title.trim();
      row.error = "";
      if (!row.title) {
        row.error = "Title is required.";
        invalid = true;
      } else if (row.title.length > 200) {
        row.error = "Title must be 200 characters or fewer.";
        invalid = true;
      }
    }
    if (invalid) {
      bulkError = "Fix the highlighted rows before adding parts.";
      render();
      return;
    }
    const partsPayload = bulkRows.map((row) => {
      const entry: { title: string; owner_id?: string; due_on?: string } = { title: row.title };
      if (row.owner_id) entry.owner_id = row.owner_id;
      if (row.due_on) entry.due_on = row.due_on;
      return entry;
    });
    bulkBusy = true;
    bulkError = "";
    bulkMessage = "";
    render();
    try {
      const result = await api<BulkPartsResponse>(
        "POST",
        `/api/items/${encodeURIComponent(itemId)}/parts`,
        { parts: partsPayload },
      );
      if (!detailRouteActive()) return;
      let createdCount = 0;
      let failedCount = 0;
      const failedRows: BulkPartRow[] = [];
      const results = Array.isArray(result?.results) ? result.results : null;
      if (results) {
        bulkRows.forEach((row, index) => {
          const entry = results[index];
          const rec =
            entry && typeof entry === "object" ? (entry as Record<string, unknown>) : null;
          const ok = rec ? rec.ok !== false : true;
          if (ok) {
            createdCount += 1;
          } else {
            failedCount += 1;
            const message =
              rec && typeof rec.error === "string" && rec.error.trim()
                ? rec.error.trim()
                : "Could not create this part.";
            failedRows.push({ ...row, error: message });
          }
        });
      } else if (Array.isArray(result?.items)) {
        createdCount = result.items.length;
      } else if (Array.isArray(result?.parts)) {
        createdCount = result.parts.length;
      } else if (typeof result?.created === "number") {
        createdCount = result.created;
      } else {
        createdCount = partsPayload.length;
      }
      if (failedCount > 0) {
        bulkRows = failedRows.map((row) => ({ ...row, key: ++bulkKey }));
        bulkError = `Added ${createdCount} part${createdCount === 1 ? "" : "s"}; ${failedCount} failed.`;
      } else {
        bulkRows = [newBulkRow()];
        bulkMessage = `Added ${createdCount} part${createdCount === 1 ? "" : "s"}.`;
      }
      await load();
    } catch (err) {
      if (detailRouteActive()) {
        const message = err instanceof Error && err.message ? err.message : String(err);
        let mapped = false;
        for (const piece of message.split("; ")) {
          const match = /^parts\.(\d+)(?:\.[\w-]+)*:\s*(.+)$/.exec(piece.trim());
          if (!match) continue;
          const row = bulkRows[Number(match[1])];
          if (row) {
            row.error = match[2];
            mapped = true;
          }
        }
        bulkError = mapped
          ? "Fix the highlighted rows before adding parts."
          : message;
      }
    } finally {
      bulkBusy = false;
      if (detailRouteActive()) render();
    }
  }

  async function proposeParts(): Promise<void> {
    if (proposing || creatingProposal || busy || partsBusy || bulkBusy) return;
    proposing = true;
    proposalOpen = true;
    proposalError = "";
    proposalMessage = "";
    proposalDrafts = [];
    render();
    try {
      const result = await api<PartProposalResponse>(
        "POST",
        `/api/items/${encodeURIComponent(itemId)}/parts/propose`,
      );
      if (!detailRouteActive()) return;
      const rawList: unknown[] = Array.isArray(result?.parts)
        ? result.parts
        : Array.isArray(result?.proposal)
          ? result.proposal
          : [];
      const drafts: PartProposalDraft[] = [];
      for (const entry of rawList) {
        if (!entry || typeof entry !== "object") continue;
        const rec = entry as PartProposalRaw;
        const title = typeof rec.title === "string" ? rec.title.trim() : "";
        if (!title) continue;
        const rawOwnerId =
          typeof rec.suggested_owner_person_id === "string"
            ? rec.suggested_owner_person_id
            : "";
        const rawOwnerName =
          typeof rec.suggested_owner_name === "string"
            ? rec.suggested_owner_name.trim()
            : "";
        const ownerPerson = rawOwnerId
          ? state.people.find((person) => person.id === rawOwnerId)
          : rawOwnerName
            ? state.people.find((person) => person.name === rawOwnerName)
            : undefined;
        const note = typeof rec.note === "string" ? rec.note.trim() : "";
        drafts.push({
          key: ++proposalKey,
          title,
          owner_id: ownerPerson?.id ?? "",
          note,
          status: "idle",
          error: "",
          created_id: "",
        });
      }
      if (drafts.length === 0) {
        proposalDrafts = [];
        proposalError = "AI did not return any usable part suggestions.";
      } else {
        proposalDrafts = drafts;
      }
    } catch (err) {
      if (detailRouteActive()) {
        proposalDrafts = [];
        proposalError = proposalErrorMessage(err);
      }
    } finally {
      proposing = false;
      if (detailRouteActive()) render();
    }
  }

  async function createProposedParts(): Promise<void> {
    if (creatingProposal || proposing || partsBusy || bulkBusy || busy) return;
    let invalid = false;
    for (const draft of proposalDrafts) {
      if (draft.status === "created") continue;
      draft.title = draft.title.trim();
      if (!draft.title) {
        draft.status = "failed";
        draft.error = "Title is required.";
        invalid = true;
      } else if (draft.title.length > 200) {
        draft.status = "failed";
        draft.error = "Title must be 200 characters or fewer.";
        invalid = true;
      }
    }
    if (invalid) {
      proposalError = "Fix the highlighted part titles before creating.";
      render();
      return;
    }
    if (proposalDrafts.every((draft) => draft.status === "created")) return;
    creatingProposal = true;
    proposalError = "";
    proposalMessage = "";
    render();
    let createdCount = 0;
    let failedCount = 0;
    try {
      for (const draft of proposalDrafts) {
        if (draft.status === "created") continue;
        if (!detailRouteActive()) break;
        draft.status = "creating";
        draft.error = "";
        render();
        try {
          const payload: Record<string, unknown> = { title: draft.title };
          if (draft.owner_id) payload.owner_id = draft.owner_id;
          if (draft.note) payload.details = draft.note;
          const result = await api<{ item?: WorkItem }>(
            "POST",
            `/api/items/${encodeURIComponent(itemId)}/parts`,
            payload,
          );
          draft.status = "created";
          draft.created_id = result?.item?.id ?? "";
          createdCount += 1;
        } catch (err) {
          draft.status = "failed";
          draft.error = err instanceof Error && err.message ? err.message : String(err);
          failedCount += 1;
        }
        if (detailRouteActive()) render();
      }
    } finally {
      creatingProposal = false;
    }
    if (createdCount > 0) {
      proposalMessage =
        failedCount === 0
          ? `Created ${createdCount} part${createdCount === 1 ? "" : "s"}.`
          : `Created ${createdCount} part${createdCount === 1 ? "" : "s"}; ${failedCount} failed.`;
      await load();
    } else if (detailRouteActive()) {
      render();
    }
  }

  function removeProposalDraft(key: number): void {
    if (creatingProposal || proposing) return;
    proposalDrafts = proposalDrafts.filter((draft) => draft.key !== key);
    proposalError = "";
    if (proposalDrafts.length === 0) {
      proposalOpen = false;
      proposalMessage = "";
    }
    render();
  }

  function closeProposal(): void {
    if (creatingProposal || proposing) return;
    proposalOpen = false;
    proposalDrafts = [];
    proposalError = "";
    proposalMessage = "";
    render();
  }

  function renderProposalRow(draft: PartProposalDraft): HTMLElement {
    if (draft.status === "created") {
      return el(
        "li",
        { class: "part-ai-row part-ai-row-created" },
        el(
          "div",
          { class: "part-ai-created" },
          el("span", { class: "badge part-ai-badge-created" }, "Created"),
          draft.created_id
            ? el(
                "a",
                {
                  class: "part-link",
                  href: `#/work/${encodeURIComponent(draft.created_id)}`,
                },
                draft.title,
              )
            : el("span", { class: "part-ai-created-title" }, draft.title),
        ),
      );
    }
    const locked = creatingProposal || proposing || draft.status === "creating";
    const errorP =
      draft.status === "failed" && draft.error
        ? el("p", { class: "part-ai-error inline-message inline-error", role: "alert" }, draft.error)
        : null;
    const titleInput = el("input", {
      class: "input part-ai-title-input",
      type: "text",
      value: draft.title,
      maxLength: 200,
      placeholder: "Part title",
      "aria-label": "Suggested part title",
      disabled: locked,
      oninput: (event: Event) => {
        draft.title = (event.target as HTMLInputElement).value;
        if (draft.status === "failed") {
          draft.status = "idle";
          draft.error = "";
          if (errorP) {
            errorP.textContent = "";
            errorP.hidden = true;
          }
        }
      },
    });
    const ownerSelect = el(
      "select",
      {
        class: "select part-ai-owner",
        "aria-label": "Suggested part owner",
        disabled: locked,
        onchange: (event: Event) => {
          draft.owner_id = (event.target as HTMLSelectElement).value;
        },
      },
      el("option", { value: "", selected: draft.owner_id === "" }, "Unassigned"),
      state.people.map((person) =>
        el(
          "option",
          { value: person.id, selected: draft.owner_id === person.id },
          person.name,
        ),
      ),
    );
    const row = el(
      "li",
      { class: `part-ai-row part-ai-row-${draft.status}` },
      el(
        "div",
        { class: "part-ai-fields" },
        el(
          "div",
          { class: "part-ai-field" },
          el("span", { class: "field-label" }, "Title"),
          titleInput,
        ),
        el(
          "div",
          { class: "part-ai-field" },
          el("span", { class: "field-label" }, "Owner"),
          ownerSelect,
        ),
      ),
    );
    if (draft.note) {
      row.appendChild(el("p", { class: "muted small part-ai-row-note" }, draft.note));
    }
    if (draft.status === "creating") {
      row.appendChild(el("p", { class: "muted small part-ai-row-status" }, "Creating…"));
    }
    if (errorP) row.appendChild(errorP);
    row.appendChild(
      el(
        "button",
        {
          class: "btn part-ai-remove",
          type: "button",
          disabled: locked,
          "aria-label": `Remove suggested part: ${draft.title || "untitled"}`,
          onclick: () => removeProposalDraft(draft.key),
        },
        "Remove",
      ),
    );
    return row;
  }

  function renderProposalSection(): HTMLElement {
    const section = el("div", { class: "part-ai" });
    const busyNow = proposing || creatingProposal || partsBusy || bulkBusy || busy;
    if (!proposalOpen || proposalDrafts.length === 0) {
      section.appendChild(
        el(
          "div",
          { class: "part-ai-bar" },
          el(
            "button",
            {
              class: "btn part-ai-suggest",
              type: "button",
              disabled: busyNow,
              onclick: () => {
                void proposeParts();
              },
            },
            proposing ? "Suggesting…" : "Suggest parts with AI",
          ),
          el(
            "span",
            { class: "muted small part-ai-hint" },
            "Drafts only — nothing is created until you confirm.",
          ),
        ),
      );
    }
    if (proposalOpen) {
      const panel = el("div", {
        class: "part-ai-panel",
        role: "region",
        "aria-label": "AI part suggestions",
      });
      if (proposing) {
        panel.appendChild(
          el("p", { class: "part-ai-status", role: "status" }, "Asking AI for part suggestions…"),
        );
      }
      if (proposalError) panel.appendChild(errorBox(proposalError));
      if (proposalDrafts.length > 0) {
        panel.appendChild(
          el(
            "p",
            { class: "muted small part-ai-note" },
            "Review and edit the suggested parts. Nothing is created until you choose Create these parts.",
          ),
        );
        panel.appendChild(
          el(
            "ul",
            { class: "part-ai-list" },
            proposalDrafts.map((draft) => renderProposalRow(draft)),
          ),
        );
        if (proposalMessage) {
          panel.appendChild(
            el("p", { class: "part-ai-status", role: "status" }, proposalMessage),
          );
        }
        const actions = el("div", { class: "part-ai-actions" });
        const pending = proposalDrafts.filter((draft) => draft.status !== "created");
        if (pending.length > 0) {
          actions.appendChild(
            el(
              "button",
              {
                class: "btn btn-primary part-ai-create",
                type: "button",
                disabled: creatingProposal || proposing || partsBusy || bulkBusy || busy,
                onclick: () => {
                  void createProposedParts();
                },
              },
              creatingProposal ? "Creating…" : "Create these parts",
            ),
          );
        }
        actions.appendChild(
          el(
            "button",
            {
              class: "btn part-ai-cancel",
              type: "button",
              disabled: creatingProposal || proposing,
              onclick: () => closeProposal(),
            },
            "Cancel",
          ),
        );
        panel.appendChild(actions);
      } else {
        if (proposalMessage) {
          panel.appendChild(
            el("p", { class: "part-ai-status", role: "status" }, proposalMessage),
          );
        }
        if (!proposing) {
          panel.appendChild(
            el(
              "div",
              { class: "part-ai-actions" },
              el(
                "button",
                {
                  class: "btn part-ai-cancel",
                  type: "button",
                  disabled: creatingProposal,
                  onclick: () => closeProposal(),
                },
                "Cancel",
              ),
            ),
          );
        }
      }
      section.appendChild(panel);
    }
    return section;
  }

  function renderBulkParts(): HTMLElement {
    const locked = bulkBusy || partsBusy || bulkBusy || busy || proposing || creatingProposal;
    const section = el("div", { class: "part-bulk" });
    const toggle = el(
      "button",
      {
        class: "btn part-bulk-toggle",
        type: "button",
        "aria-expanded": bulkOpen ? "true" : "false",
        disabled: locked,
        onclick: () => {
          if (locked) return;
          bulkOpen = !bulkOpen;
          bulkError = "";
          bulkMessage = "";
          if (bulkOpen && bulkRows.length === 0) bulkRows = [newBulkRow()];
          render();
        },
      },
      bulkOpen ? "Close bulk add" : "Add parts",
    );
    section.appendChild(
      el(
        "div",
        { class: "part-bulk-bar" },
        toggle,
        el(
          "span",
          { class: "muted small part-bulk-hint" },
          bulkOpen ? `Add up to ${BULK_PARTS_MAX} parts at once.` : "Add several parts in one go.",
        ),
      ),
    );
    if (!bulkOpen) {
      if (bulkMessage) {
        section.appendChild(el("p", { class: "part-bulk-status", role: "status" }, bulkMessage));
      }
      return section;
    }
    if (bulkRows.length === 0) bulkRows = [newBulkRow()];
    if (bulkError) section.appendChild(errorBox(bulkError));
    const list = el("div", { class: "part-bulk-list" });
    bulkRows.forEach((row, index) => {
      const rowError = row.error
        ? el("p", { class: "part-bulk-row-error inline-message inline-error", role: "alert" }, row.error)
        : null;
      const titleInput = el("input", {
        class: "input part-bulk-title",
        type: "text",
        placeholder: "Part title",
        "aria-label": `Part ${index + 1} title`,
        value: row.title,
        maxLength: 200,
        disabled: locked,
        oninput: (event: Event) => {
          row.title = (event.target as HTMLInputElement).value;
          if (row.error) {
            row.error = "";
            if (rowError) {
              rowError.textContent = "";
              rowError.hidden = true;
            }
          }
        },
      });
      const ownerSelect = el(
        "select",
        {
          class: "select part-bulk-owner",
          "aria-label": `Part ${index + 1} owner`,
          disabled: locked,
          onchange: (event: Event) => {
            row.owner_id = (event.target as HTMLSelectElement).value;
          },
        },
        el("option", { value: "", selected: row.owner_id === "" }, "Unassigned"),
        state.people.map((person) =>
          el(
            "option",
            { value: person.id, selected: row.owner_id === person.id },
            person.name,
          ),
        ),
      );
      const dueInput = el("input", {
        class: "input part-bulk-due",
        type: "date",
        "aria-label": `Part ${index + 1} due date`,
        value: row.due_on,
        disabled: locked,
        oninput: (event: Event) => {
          row.due_on = (event.target as HTMLInputElement).value;
        },
      });
      const removeBtn = el(
        "button",
        {
          class: "btn part-bulk-remove",
          type: "button",
          "aria-label": `Remove part ${index + 1}`,
          disabled: locked || bulkRows.length <= 1,
          title: bulkRows.length <= 1 ? "At least one row is required" : "",
          onclick: () => {
            if (locked) return;
            bulkRows = bulkRows.filter((entry) => entry.key !== row.key);
            if (bulkRows.length === 0) bulkRows = [newBulkRow()];
            bulkError = "";
            render();
          },
        },
        "Remove",
      );
      list.appendChild(
        el(
          "div",
          { class: "part-bulk-row", role: "group", "aria-label": `Part ${index + 1}` },
          el(
            "div",
            { class: "part-bulk-fields" },
            titleInput,
            ownerSelect,
            dueInput,
            removeBtn,
          ),
          rowError,
        ),
      );
    });
    const atMax = bulkRows.length >= BULK_PARTS_MAX;
    const addRowBtn = el(
      "button",
      {
        class: "btn part-bulk-add-row",
        type: "button",
        disabled: locked || atMax,
        onclick: () => {
          if (locked || bulkRows.length >= BULK_PARTS_MAX) return;
          bulkRows.push(newBulkRow());
          bulkError = "";
          render();
        },
      },
      atMax ? `Max ${BULK_PARTS_MAX} rows` : "Add row",
    );
    const submitBtn = el(
      "button",
      {
        class: "btn btn-primary part-bulk-submit",
        type: "submit",
        disabled: locked,
      },
      bulkBusy ? "Adding…" : "Add parts",
    );
    section.appendChild(
      el(
        "form",
        {
          class: "part-bulk-form",
          onsubmit: (event: Event) => {
            event.preventDefault();
            void addPartsBulk();
          },
        },
        list,
        el(
          "div",
          { class: "part-bulk-actions" },
          addRowBtn,
          submitBtn,
        ),
        bulkMessage ? el("p", { class: "part-bulk-status", role: "status" }, bulkMessage) : null,
      ),
    );
    return section;
  }

  function partsCard(current: WorkItem): HTMLElement | null {
    const parts = current.parts ?? [];
    const parent = current.parent ?? null;
    const allowed = canSplit(current);
    if (!parent && parts.length === 0 && !allowed) return null;

    const doneCount = parts.filter((part) => part.state === "done").length;
    const overdueCount = partsOverdueCount(current);
    const rollupOverdue = partsRollupOverdue(current);
    const heading = parent && parts.length === 0 && !allowed ? "Parent" : "Parts";
    const card = el(
      "section",
      { class: "card parts-card" },
      el(
        "div",
        { class: "card-head" },
        el("h2", null, heading),
        parts.length > 0
          ? el(
              "span",
              { class: "parts-head-meta" },
              el(
                "span",
                { class: "badge part-progress" },
                `${doneCount} of ${parts.length} parts done`,
              ),
              overdueCount > 0
                ? el(
                    "span",
                    {
                      class: "badge part-overdue-badge",
                      title: `${overdueCount} part${overdueCount === 1 ? "" : "s"} overdue`,
                    },
                    `${overdueCount} overdue`,
                  )
                : rollupOverdue
                  ? el("span", { class: "badge part-overdue-badge" }, "Overdue")
                  : null,
            )
          : null,
      ),
    );
    if (errors.parts) card.appendChild(errorBox(errors.parts));

    if (parent) {
      const parentOverdue =
        parent.rollup_overdue === true || (parent.parts_overdue ?? 0) > 0;
      card.appendChild(
        el(
          "p",
          { class: "part-parent" },
          "Part of ",
          el(
            "a",
            {
              class: "part-parent-link",
              href: `#/work/${encodeURIComponent(parent.id)}`,
            },
            parent.title || parent.id,
          ),
          parentOverdue
            ? el(
                "span",
                {
                  class: "badge part-overdue-badge part-parent-overdue",
                  title: "One or more parts of this parent are overdue",
                },
                "Parent overdue",
              )
            : null,
        ),
      );
    }

    if (parts.length > 0) {
      const today = todayStr();
      card.appendChild(
        el(
          "ul",
          { class: "part-list" },
          parts.map((part) => {
            const overdue = partIsOverdue(part, today);
            return el(
              "li",
              { class: `part-row${overdue ? " part-row-overdue" : ""}` },
              el(
                "a",
                {
                  class: "part-link",
                  href: `#/work/${encodeURIComponent(part.id)}`,
                },
                part.title || part.id,
              ),
              el(
                "span",
                { class: "part-meta" },
                el(
                  "span",
                  { class: "part-owner muted small" },
                  part.owner_name || "Unassigned",
                ),
                stateBadge(part.state),
                dueChip(part.due_on ?? null, today),
              ),
            );
          }),
        ),
      );
    }

    if (allowed) {
      if (parts.length === 0) {
        card.appendChild(el("p", { class: "muted part-empty" }, "No parts yet."));
      }
      if (aiSplitEnabled()) {
        if (current.team_id) {
          card.appendChild(renderProposalSection());
        } else {
          card.appendChild(
            el(
              "p",
              { class: "muted small part-ai-team-hint" },
              "AI split suggestions need a team on this item.",
            ),
          );
        }
      }
      const titleInput = el("input", {
        class: "input",
        type: "text",
        placeholder: "Part title",
        "aria-label": "Part title",
        value: partDraft.title,
        disabled: partsBusy || bulkBusy || busy,
        oninput: (event: Event) => {
          partDraft.title = (event.target as HTMLInputElement).value;
        },
      });
      const ownerSelect = el(
        "select",
        {
          class: "select",
          "aria-label": "Part owner",
          disabled: partsBusy || bulkBusy || busy,
          onchange: (event: Event) => {
            partDraft.owner_id = (event.target as HTMLSelectElement).value;
          },
        },
        el("option", { value: "", selected: partDraft.owner_id === "" }, "Unassigned"),
        state.people.map((person) =>
          el(
            "option",
            { value: person.id, selected: partDraft.owner_id === person.id },
            person.name,
          ),
        ),
      );
      const dueInput = el("input", {
        class: "input",
        type: "date",
        "aria-label": "Part due date",
        value: partDraft.due_on,
        disabled: partsBusy || bulkBusy || busy,
        oninput: (event: Event) => {
          partDraft.due_on = (event.target as HTMLInputElement).value;
        },
      });
      const selectedType = partDraft.type_id || current.type_id;
      const typeSelect = el(
        "select",
        {
          class: "select",
          "aria-label": "Part work type",
          disabled: partsBusy || bulkBusy || busy || state.types.length === 0,
          onchange: (event: Event) => {
            partDraft.type_id = (event.target as HTMLSelectElement).value;
          },
        },
        state.types.map((type) =>
          el(
            "option",
            { value: type.id, selected: type.id === selectedType },
            type.name,
          ),
        ),
      );
      const submit = el(
        "button",
        {
          class: "btn btn-primary part-submit",
          type: "submit",
          disabled: partsBusy || bulkBusy || busy,
        },
        partsBusy ? "Adding…" : "Add part",
      );
      card.appendChild(
        el(
          "form",
          {
            class: "part-form",
            onsubmit: (event: Event) => {
              event.preventDefault();
              void addPart(current);
            },
          },
          el(
            "div",
            { class: "field" },
            el("label", { class: "field-label" }, "Part title"),
            titleInput,
          ),
          el(
            "div",
            { class: "part-form-grid" },
            el(
              "div",
              { class: "field" },
              el("label", { class: "field-label" }, "Owner"),
              ownerSelect,
            ),
            el(
              "div",
              { class: "field" },
              el("label", { class: "field-label" }, "Due date"),
              dueInput,
            ),
            el(
              "div",
              { class: "field" },
              el("label", { class: "field-label" }, "Type"),
              typeSelect,
            ),
          ),
          el("div", { class: "part-form-actions" }, submit),
        ),
      );
      card.appendChild(renderBulkParts());
    }
    return card;
  }

  function historyCard(current: WorkItem): HTMLElement {
    const events = current.events ?? [];
    const people = peopleMap();
    const card = el("section", { class: "card history-card" }, el("h2", null, "History"));
    if (events.length === 0) {
      card.appendChild(el("p", { class: "muted" }, "No history yet."));
      return card;
    }
    card.appendChild(
      el(
        "ol",
        { class: "history-list" },
        events.map((event) => {
          const lines = eventDetailLines(event, people, current.fields);
          return el(
            "li",
            { class: "history-row" },
            el(
              "div",
              { class: "history-head" },
              el("span", { class: "history-action" }, actionLabel(event.action)),
              el(
                "span",
                { class: "history-at muted small", title: event.at },
                formatDateTime(event.at),
              ),
            ),
            lines.length
              ? el(
                  "div",
                  { class: "history-detail" },
                  lines.map((line) => el("div", { class: "history-detail-line" }, line)),
                )
              : null,
            el("div", { class: "history-actor muted small" }, event.actor_label ?? "System"),
          );
        }),
      ),
    );
    return card;
  }

  async function toggleArchive(current: WorkItem): Promise<void> {
    if (archiving || busy) return;
    if (isOfflineNow()) {
      archiveError = "Archive changes need a connection. Try again when online.";
      render();
      return;
    }
    archiving = true;
    archiveError = "";
    render();
    try {
      const action = current.archived_at ? "unarchive" : "archive";
      const result = await api<WorkItem | { item?: WorkItem } | null>(
        "POST",
        `/api/items/${encodeURIComponent(current.id)}/${action}`,
      );
      const updated =
        result && typeof result === "object" && "item" in result && result.item
          ? result.item
          : (result as WorkItem | null);
      if (updated && updated.id) item = updated;
      else await load();
    } catch (err) {
      archiveError = err instanceof Error ? err.message : String(err);
    } finally {
      archiving = false;
      render();
    }
  }

  function actionsCard(current: WorkItem): HTMLElement {
    const card = el(
      "section",
      { class: "card actions-card" },
      el("h2", null, "State actions"),
    );
    if (errors.actions) card.appendChild(errorBox(errors.actions));
    if (archiveError) card.appendChild(errorBox(archiveError));
    const queuedTransitions = queuedOpsForItem().filter((op) => op.type === "transition");
    if (queuedTransitions.length > 0) {
      card.appendChild(
        el(
          "div",
          { class: "queued-list" },
          queuedTransitions.map((op) =>
            el(
              "p",
              { class: `queued-note${op.status === "failed" ? " queued-failed" : ""}` },
              `${op.label} — ${queuedStatusText(op)}`,
            ),
          ),
        ),
      );
    }
    if (state.user?.role === "viewer") {
      card.appendChild(el("p", { class: "muted" }, "Read-only role"));
      return card;
    }

    const steps = current.steps ?? [];
    const pendingSteps = steps.filter((step) => !step.done).map((step) => step.label);
    const requirePhoto = current.require_photo === true;
    const queuedPhotoCount = queuedOpsForItem().filter(
      (op) => op.type === "photo" && op.status !== "failed",
    ).length;
    const missingPhoto =
      requirePhoto &&
      (current.attachments ?? []).length === 0 &&
      queuedPhotoCount === 0;
    const missingFields = (current.fields ?? [])
      .filter((def) => def.required && normalizeFieldInput(def, def.value) === null)
      .map((def) => def.label);
    const parts = current.parts ?? [];
    const openParts = parts.filter((part) => part.state !== "done");
    const canComplete =
      pendingSteps.length === 0 &&
      current.steps_done >= current.steps_total &&
      !missingPhoto &&
      missingFields.length === 0 &&
      openParts.length === 0;

    const actionButton = (
      label: string,
      cls: string,
      action: string,
      extras: Record<string, unknown> | (() => Record<string, unknown>) = {},
      disabled = false,
    ) =>
      el(
        "button",
        {
          class: `btn ${cls}`,
          type: "button",
          disabled: busy || disabled,
          onclick: () =>
            void doTransition(action, typeof extras === "function" ? extras() : extras),
        },
        label,
      );

    const completeGroup = (): HTMLElement => {
      const group = el("div", { class: "action-group" });
      const proofInput = el("textarea", {
        class: "textarea",
        rows: 2,
        placeholder: "Proof note — what was done or verified (optional)",
        "aria-label": "Proof note",
        value: drafts.proof,
        disabled: busy || !canComplete,
        oninput: (event: Event) => {
          drafts.proof = (event.target as HTMLTextAreaElement).value;
        },
      });
      group.appendChild(proofInput);
      group.appendChild(
        actionButton("Complete", "btn-primary", "complete", () => ({ proof_note: drafts.proof.trim() }), !canComplete),
      );
      if (!canComplete) {
        const reasons: string[] = [];
        if (pendingSteps.length > 0) reasons.push(`Open steps: ${pendingSteps.join(", ")}.`);
        if (missingPhoto) {
          reasons.push("A photo is required to complete this work — add one in the Photos card.");
        }
        if (missingFields.length > 0) {
          reasons.push(`Required fields: ${missingFields.join(", ")}.`);
        }
        if (openParts.length > 0) {
          reasons.push(`Open parts: ${openParts.map((part) => part.title).join(", ")}.`);
        }
        if (reasons.length === 0) reasons.push("Complete is not available yet.");
        group.appendChild(
          el("p", { class: "action-warning" }, `Complete is disabled. ${reasons.join(" ")}`),
        );
      }
      return group;
    };

    const blockGroup = (): HTMLElement => {
      const reasonInput = el("input", {
        class: "input",
        type: "text",
        placeholder: "Reason for blocking",
        "aria-label": "Block reason",
        value: drafts.block,
        disabled: busy,
        oninput: (event: Event) => {
          drafts.block = (event.target as HTMLInputElement).value;
        },
      });
      return el(
        "div",
        { class: "action-group" },
        reasonInput,
        actionButton("Block", "btn-warn", "block", () => ({ reason: drafts.block.trim() })),
      );
    };

    const cancelGroup = (): HTMLElement => {
      const reasonInput = el("input", {
        class: "input",
        type: "text",
        placeholder: "Reason for cancelling (optional)",
        "aria-label": "Cancel reason",
        value: drafts.cancel,
        disabled: busy,
        oninput: (event: Event) => {
          drafts.cancel = (event.target as HTMLInputElement).value;
        },
      });
      return el(
        "div",
        { class: "action-group action-cancel" },
        reasonInput,
        actionButton("Cancel", "btn-danger", "cancel", () => ({ reason: drafts.cancel.trim() })),
      );
    };

    if (current.state === "open") {
      card.appendChild(
        el("div", { class: "action-group" }, actionButton("Start", "btn-primary", "start")),
      );
      card.appendChild(completeGroup());
      card.appendChild(cancelGroup());
    } else if (current.state === "in_progress") {
      card.appendChild(blockGroup());
      card.appendChild(completeGroup());
      card.appendChild(cancelGroup());
    } else if (current.state === "blocked") {
      card.appendChild(
        el(
          "p",
          { class: "blocked-note" },
          el("span", { class: "field-label" }, "Blocked reason"),
          el("span", { class: "blocked-reason" }, current.blocked_reason || "No reason recorded"),
        ),
      );
      card.appendChild(
        el("div", { class: "action-group" }, actionButton("Resume", "btn-primary", "resume")),
      );
      card.appendChild(cancelGroup());
    } else if (current.state === "done" || current.state === "cancelled") {
      card.appendChild(
        el("div", { class: "action-group" }, actionButton("Reopen", "btn-primary", "reopen")),
      );
      card.appendChild(
        el(
          "p",
          { class: "muted small" },
          current.state === "done"
            ? "Reopening returns the item to Open; checklist ticks and history stay."
            : "Reopening returns the item to Open so it can be worked again.",
        ),
      );
      if (state.user?.role === "admin" || state.user?.role === "manager") {
        card.appendChild(
          el(
            "div",
            { class: "action-group archive-action-group" },
            el(
              "button",
              {
                class: "btn archive-btn",
                type: "button",
                disabled: busy || archiving,
                onclick: () => {
                  void toggleArchive(current);
                },
              },
              archiving
                ? "Saving…"
                : current.archived_at
                  ? "Unarchive"
                  : "Archive",
            ),
          ),
        );
      }
    }

    return card;
  }

  function canEditTeam(current: WorkItem): boolean {
    const role = state.user?.role ?? "";
    if (role === "viewer") return false;
    if (role === "admin" || role === "manager") return true;
    if (role !== "member") return false;
    if (!current.team_id) return true;
    const team = state.teams.find((entry) => entry.id === current.team_id);
    if (!team) return true;
    const personId = state.user?.person_id ?? "";
    const hasActiveLead = Boolean(
      team.lead_id && state.people.some((person) => person.id === team.lead_id),
    );
    if (hasActiveLead) return personId !== "" && personId === team.lead_id;
    const actor = state.people.find((person) => person.id === personId);
    return Boolean(actor && actor.team_id === current.team_id);
  }

  function canClaimTask(current: WorkItem): boolean {
    if (!current.team_id || current.owner_id) return false;
    const role = state.user?.role ?? "";
    const personId = state.user?.person_id ?? "";
    if (!personId) return false;
    if (role === "admin" || role === "manager") return true;
    if (role !== "member") return false;
    const team = state.teams.find((entry) => entry.id === current.team_id);
    if (!team) return false;
    const hasActiveLead = Boolean(
      team.lead_id && state.people.some((person) => person.id === team.lead_id),
    );
    if (hasActiveLead) return personId === team.lead_id;
    const actor = state.people.find((person) => person.id === personId);
    return Boolean(actor && actor.team_id === current.team_id);
  }

  function assignmentCard(current: WorkItem): HTMLElement {
    const card = el("section", { class: "card assignment-card" }, el("h2", null, "Assignment"));
    if (errors.assign) card.appendChild(errorBox(errors.assign));
    const readOnly = state.user?.role === "viewer";
    const teamEditable = canEditTeam(current);
    const claimPersonId = state.user?.person_id ?? "";
    const canClaim = canClaimTask(current);
    const active = activeTeams();
    let currentTeamLabel = "Current team";
    if (current.team_id && !active.some((team) => team.id === current.team_id)) {
      const known = state.teams.find((team) => team.id === current.team_id);
      currentTeamLabel = known
        ? `${known.name} (inactive)`
        : current.team_name || "Current team";
    }
    const teamSelect = el(
      "select",
      {
        class: "select",
        disabled: busy || readOnly || !teamEditable,
        "aria-label": "Team",
        onchange: (event: Event) => {
          const value = (event.target as HTMLSelectElement).value;
          void patch({ team_id: value || null });
        },
      },
      el("option", { value: "", selected: !current.team_id }, "No team"),
      active.map((team) =>
        el(
          "option",
          { value: team.id, selected: team.id === current.team_id },
          team.name,
        ),
      ),
      current.team_id && !active.some((team) => team.id === current.team_id)
        ? el("option", { value: current.team_id, selected: true }, currentTeamLabel)
        : null,
    );

    const ownerSelect = el(
      "select",
      {
        class: "select",
        disabled: busy || readOnly,
        "aria-label": "Owner",
        onchange: (event: Event) => {
          const value = (event.target as HTMLSelectElement).value;
          void patch({ owner_id: value || null });
        },
      },
      el("option", { value: "", selected: !current.owner_id }, "Unassigned"),
      state.people.map((person) =>
        el("option", { value: person.id, selected: person.id === current.owner_id }, person.name),
      ),
    );

    const dueInput = el("input", {
      class: "input",
      type: "date",
      value: current.due_on ?? "",
      disabled: busy || readOnly,
      "aria-label": "Due date",
      onchange: (event: Event) => {
        const value = (event.target as HTMLInputElement).value;
        void patch({ due_on: value || null });
      },
    });

    const info = dueInfo(current.due_on, todayStr());
    const dueLine = el(
      "p",
      { class: `due-line due-${info.tone}`, title: current.due_on ? `Due date: ${info.dateText}` : "No due date" },
      current.due_on ? `${info.text} · ${info.dateText}` : info.text,
    );

    const activeAssetOptions = state.assets.filter((asset) => asset.active !== false);
    const assetSelect = el(
      "select",
      {
        class: "select",
        disabled: busy || readOnly,
        "aria-label": "Asset",
        onchange: (event: Event) => {
          const value = (event.target as HTMLSelectElement).value;
          void patch({ asset_id: value || null });
        },
      },
      el("option", { value: "", selected: !current.asset_id }, "No asset"),
      activeAssetOptions.map((asset) =>
        el(
          "option",
          { value: asset.id, selected: asset.id === current.asset_id },
          asset.path || asset.name,
        ),
      ),
      current.asset_id && !activeAssetOptions.some((asset) => asset.id === current.asset_id)
        ? el(
            "option", { value: current.asset_id, selected: true },
            current.asset_path || current.asset_name || current.asset_id,
          )
        : null,
    );

    const prioritySelect = el(
      "select",
      {
        class: "select",
        disabled: busy || readOnly,
        "aria-label": "Priority",
        onchange: (event: Event) => {
          void patch({ priority: (event.target as HTMLSelectElement).value });
        },
      },
      ["low", "normal", "high"].map((priority) =>
        el(
          "option",
          { value: priority, selected: priority === current.priority },
          priorityLabel(priority),
        ),
      ),
    );

    if (canClaim) {
      card.appendChild(
        el(
          "div",
          { class: "assignment-claim" },
          el(
            "button",
            {
              class: "btn btn-primary claim-task-btn",
              type: "button",
              disabled: busy,
              onclick: () => {
                void patch({ owner_id: claimPersonId });
              },
            },
            "Claim task",
          ),
        ),
      );
    }
    card.appendChild(
      el(
        "div",
        { class: "field" },
        el("label", { class: "field-label" }, "Owner"),
        ownerSelect,
      ),
    );
    card.appendChild(
      el(
        "div",
        { class: "field" },
        el("label", { class: "field-label" }, "Team"),
        teamSelect,
      ),
    );
    card.appendChild(
      el(
        "div",
        { class: "field" },
        el("label", { class: "field-label" }, "Asset"),
        assetSelect,
      ),
    );
    card.appendChild(
      el(
        "div",
        { class: "field" },
        el("label", { class: "field-label" }, "Due date"),
        dueInput,
        dueLine,
      ),
    );
    card.appendChild(
      el(
        "div",
        { class: "field" },
        el("label", { class: "field-label" }, "Priority"),
        prioritySelect,
      ),
    );
    return card;
  }

  async function load(): Promise<void> {
    const id = ++requestId;
    loading = true;
    loadError = "";
    notFound = false;
    render();
    try {
      const [data] = await Promise.all([
        api<WorkItem>("GET", `/api/items/${encodeURIComponent(itemId)}`),
        loadTeams(),
        loadAssets(),
        loadTagSuggestions(),
      ]);
      if (id !== requestId) return;
      item = data;
    } catch (err) {
      if (id !== requestId) return;
      item = null;
      if (err instanceof ApiError && err.status === 404) notFound = true;
      else loadError = err instanceof Error ? err.message : String(err);
    } finally {
      if (id === requestId) {
        loading = false;
        render();
      }
    }
  }

  async function toggleStep(step: ChecklistStep): Promise<void> {
    if (busy) return;
    busy = true;
    togglingStepId = step.id;
    errors.checklist = "";
    render();
    const nextDone = !step.done;
    const enqueue = async (): Promise<void> => {
      try {
        await enqueueOfflineOp({
          type: "step",
          item_id: itemId,
          payload: { step_id: step.id, done: nextDone },
          label: `${nextDone ? "Check step" : "Uncheck step"}: ${step.label}`,
        });
        optimisticStep(step.id, nextDone);
      } catch (err) {
        errors.checklist = err instanceof Error ? err.message : String(err);
      }
    };
    try {
      if (isOfflineNow()) {
        await enqueue();
      } else {
        try {
          const updated = await api<WorkItem>(
            "POST",
            `/api/items/${encodeURIComponent(itemId)}/steps/${encodeURIComponent(step.id)}`,
            { done: nextDone },
          );
          item = updated;
        } catch (err) {
          if (err instanceof ApiError && err.status === 0) await enqueue();
          else errors.checklist = err instanceof Error ? err.message : String(err);
        }
      }
    } finally {
      busy = false;
      togglingStepId = null;
      render();
    }
  }

  async function doTransition(action: string, extras: Record<string, unknown> = {}): Promise<void> {
    if (busy) return;
    busy = true;
    errors.actions = "";
    render();
    const enqueue = async (): Promise<void> => {
      if (!QUEUEABLE_TRANSITIONS.has(action)) {
        errors.actions = "This action needs a connection. Try again when online.";
        return;
      }
      try {
        await enqueueOfflineOp({
          type: "transition",
          item_id: itemId,
          payload: { action, ...extras },
          label: transitionQueueLabel(action),
        });
        optimisticTransition(action, extras);
        if (action === "complete") drafts.proof = "";
        if (action === "block") drafts.block = "";
        errors.actions = "";
      } catch (err) {
        errors.actions = err instanceof Error ? err.message : String(err);
      }
    };
    try {
      if (isOfflineNow()) {
        await enqueue();
      } else {
        try {
          const updated = await api<WorkItem>(
            "POST",
            `/api/items/${encodeURIComponent(itemId)}/transition`,
            { action, ...extras },
          );
          item = updated;
          if (action === "complete") drafts.proof = "";
          if (action === "block") drafts.block = "";
          if (action === "cancel") drafts.cancel = "";
          errors.actions = "";
        } catch (err) {
          if (err instanceof ApiError && err.status === 0) await enqueue();
          else {
            errors.actions = err instanceof Error ? err.message : String(err);
            if (err instanceof ApiError && err.status === 409) void load();
          }
        }
      }
    } finally {
      busy = false;
      render();
    }
  }

  async function patch(fields: Record<string, unknown>): Promise<void> {
    if (busy) return;
    busy = true;
    errors.assign = "";
    render();
    try {
      const updated = await api<WorkItem>(
        "PATCH",
        `/api/items/${encodeURIComponent(itemId)}`,
        fields,
      );
      item = updated;
      errors.assign = "";
    } catch (err) {
      errors.assign = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
      render();
    }
  }

  render();
  void load();
  void loadComments();
}


