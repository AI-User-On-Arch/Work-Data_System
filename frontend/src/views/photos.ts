import { api, apiUpload, ApiError } from "../api.js";
import { clear, el, errorBox } from "../dom.js";
import { formatDate, formatDateTime, plural } from "../format.js";
import {
  PHOTO_RESIZE_MAX_DIMENSION,
  PHOTO_RESIZE_QUALITY,
  preparePhotoForUpload,
  type PreparedPhoto,
} from "../imageResize.js";
import { state } from "../state.js";
import {
  currentUserOps,
  enqueueOfflinePhoto,
  getQueuedPhotoBlob,
  removeOfflineOp,
  type OfflineOp,
  type OfflineOpStatus,
} from "../offlineQueue.js";
import type { Attachment, ChecklistStep, WorkItem } from "../types.js";

/** Server-validated image types (docs/Information.md "Attachments (img)"). */
export const PHOTO_ACCEPT = "image/jpeg,image/png,image/webp,image/gif";
export const PHOTO_MAX_BYTES = 10 * 1024 * 1024;
export const PHOTO_MAX_PER_ITEM = 10;
const PHOTO_TYPES = new Set([
  "image/jpeg",
  "image/png",
  "image/webp",
  "image/gif",
]);

export function attachmentFileUrl(id: string): string {
  return `/api/attachments/${encodeURIComponent(id)}/file`;
}

function errorText(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  return String(err || "Something went wrong.");
}

function offlineNow(): boolean {
  return navigator.onLine === false;
}

function uploaderName(att: Attachment): string {
  const named = att.uploaded_by_name?.trim();
  if (named) return named;
  if (att.uploaded_by && state.user?.id === att.uploaded_by) return state.user.name;
  return "Unknown";
}

function stepLabelFor(stepId: string | null, steps: ChecklistStep[]): string | null {
  if (!stepId) return null;
  return steps.find((step) => step.id === stepId)?.label ?? "Step photo";
}

function photoAlt(att: Attachment): string {
  return att.caption?.trim() || att.filename || "Photo";
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function sortOldestFirst(list: Attachment[]): Attachment[] {
  return list.slice().sort((a, b) => (a.created_at || "").localeCompare(b.created_at || ""));
}

function normalizedPhotoType(type: string): string {
  return (type || "").split(";")[0].trim().toLowerCase();
}

function validatePhotoChoice(file: File, caption: string, photoCount: number): string {
  if (!PHOTO_TYPES.has(normalizedPhotoType(file.type))) {
    return "Choose a JPEG, PNG, WebP or GIF image.";
  }
  if (file.size <= 0) return "Photo file is empty.";
  if (caption.length > 200) return "Caption must be 200 characters or fewer.";
  if (photoCount >= PHOTO_MAX_PER_ITEM) {
    return `This item already has ${PHOTO_MAX_PER_ITEM} photos (max ${PHOTO_MAX_PER_ITEM}).`;
  }
  return "";
}

function validatePreparedPhoto(photo: PreparedPhoto): string {
  if (!PHOTO_TYPES.has(normalizedPhotoType(photo.mime))) {
    return "Choose a JPEG, PNG, WebP or GIF image.";
  }
  if (!Number.isFinite(photo.size) || photo.size <= 0) return "Photo file is empty.";
  if (photo.size > PHOTO_MAX_BYTES) {
    const size = formatBytes(photo.size);
    return `Photo is too large${size ? ` (${size})` : ""}; max 10 MB.`;
  }
  return "";
}

function photoInfoText(photo: PreparedPhoto): string {
  const sizeText = formatBytes(photo.size) || `${photo.size} B`;
  if (photo.resized) {
    const from = formatBytes(photo.originalSize) || `${photo.originalSize} B`;
    const dims = photo.width && photo.height ? ` · ${photo.width}×${photo.height}` : "";
    const over = photo.size > PHOTO_MAX_BYTES ? " · still over 10 MB" : "";
    return `${photo.filename} · ${from} → ${sizeText}${dims} (resized)${over}`;
  }
  const over = photo.size > PHOTO_MAX_BYTES ? " · over 10 MB" : "";
  return `${photo.filename} · ${sizeText}${over}`;
}

const queuedPhotoUrls = new Map<string, string>();
const queuedPhotoUrlLoads = new Map<string, Promise<string | null>>();

function queuedPhotoUrl(opId: string): Promise<string | null> {
  const cached = queuedPhotoUrls.get(opId);
  if (cached) return Promise.resolve(cached);
  const pending = queuedPhotoUrlLoads.get(opId);
  if (pending) return pending;
  const load = getQueuedPhotoBlob(opId)
    .then((blob) => {
      if (!blob) return null;
      if (!currentUserOps().some((op) => op.id === opId)) return null;
      const existing = queuedPhotoUrls.get(opId);
      if (existing) return existing;
      const url = URL.createObjectURL(blob);
      queuedPhotoUrls.set(opId, url);
      return url;
    })
    .finally(() => {
      queuedPhotoUrlLoads.delete(opId);
    });
  queuedPhotoUrlLoads.set(opId, load);
  return load;
}

function pruneQueuedPhotoUrls(activeIds: Set<string>): void {
  for (const [id, url] of Array.from(queuedPhotoUrls.entries())) {
    if (activeIds.has(id)) continue;
    URL.revokeObjectURL(url);
    queuedPhotoUrls.delete(id);
  }
}

function revokeQueuedPhotoUrl(opId: string): void {
  const url = queuedPhotoUrls.get(opId);
  if (!url) return;
  URL.revokeObjectURL(url);
  queuedPhotoUrls.delete(opId);
}

let closeActiveLightbox: (() => void) | null = null;

function openLightbox(list: Attachment[], startIndex: number, steps: ChecklistStep[]): void {
  if (list.length === 0) return;
  closeActiveLightbox?.();
  const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  let index = Math.min(Math.max(startIndex, 0), list.length - 1);

  const count = el("span", { class: "lightbox-count" });
  const closeBtn = el(
    "button",
    { type: "button", class: "lightbox-btn lightbox-close", "aria-label": "Close photo viewer" },
    "✕",
  );
  const prevBtn = el(
    "button",
    { type: "button", class: "lightbox-btn lightbox-prev", "aria-label": "Previous photo" },
    "←",
  );
  const nextBtn = el(
    "button",
    { type: "button", class: "lightbox-btn lightbox-next", "aria-label": "Next photo" },
    "→",
  );
  const img = el("img", { class: "lightbox-img" });
  const caption = el("p", { class: "lightbox-caption" });
  const chip = el("span", { class: "photo-step-chip lightbox-step" });
  const meta = el("p", { class: "lightbox-meta muted small" });
  const file = el("p", { class: "lightbox-file muted small" });
  const dialog = el(
    "div",
    { class: "lightbox", role: "dialog", "aria-modal": "true", "aria-label": "Photo viewer" },
    el("div", { class: "lightbox-top" }, count, closeBtn),
    el(
      "div",
      { class: "lightbox-stage" },
      prevBtn,
      el("div", { class: "lightbox-figure" }, img),
      nextBtn,
    ),
    el("div", { class: "lightbox-info" }, caption, chip, meta, file),
  );
  const overlay = el("div", { class: "lightbox-backdrop" }, dialog);

  function show(next: number): void {
    if (next < 0 || next >= list.length) return;
    index = next;
    const att = list[index];
    img.src = attachmentFileUrl(att.id);
    img.alt = photoAlt(att);
    count.textContent = `${index + 1} / ${list.length}`;
    dialog.setAttribute("aria-label", `Photo ${index + 1} of ${list.length}: ${photoAlt(att)}`);
    const cap = att.caption?.trim() ?? "";
    caption.textContent = cap;
    caption.hidden = !cap;
    const label = stepLabelFor(att.step_id, steps);
    chip.textContent = label ?? "";
    chip.hidden = !label;
    meta.textContent = `Added by ${uploaderName(att)} · ${formatDateTime(att.created_at)}`;
    const size = formatBytes(att.size_bytes);
    file.textContent = [att.filename, size].filter(Boolean).join(" · ");
    file.hidden = !file.textContent;
    prevBtn.disabled = index === 0;
    nextBtn.disabled = index === list.length - 1;
    if (document.activeElement === prevBtn && prevBtn.disabled) {
      (nextBtn.disabled ? closeBtn : nextBtn).focus();
    } else if (document.activeElement === nextBtn && nextBtn.disabled) {
      (prevBtn.disabled ? closeBtn : prevBtn).focus();
    }
  }

  function onKeydown(ev: KeyboardEvent): void {
    if (ev.key === "Escape") {
      ev.preventDefault();
      close();
      return;
    }
    if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      show(index - 1);
      return;
    }
    if (ev.key === "ArrowRight") {
      ev.preventDefault();
      show(index + 1);
      return;
    }
    if (ev.key === "Tab") {
      const focusables = Array.from(
        dialog.querySelectorAll<HTMLElement>("button:not(:disabled), [href], [tabindex]:not([tabindex='-1'])"),
      );
      if (focusables.length === 0) return;
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement;
      if (ev.shiftKey && (active === first || !dialog.contains(active))) {
        ev.preventDefault();
        last.focus();
      } else if (!ev.shiftKey && (active === last || !dialog.contains(active))) {
        ev.preventDefault();
        first.focus();
      }
    }
  }

  const onHashChange = (): void => close();

  function close(): void {
    window.removeEventListener("hashchange", onHashChange);
    document.removeEventListener("keydown", onKeydown);
    overlay.remove();
    closeActiveLightbox = null;
    if (previousFocus?.isConnected) previousFocus.focus();
  }

  closeBtn.addEventListener("click", close);
  prevBtn.addEventListener("click", () => show(index - 1));
  nextBtn.addEventListener("click", () => show(index + 1));
  overlay.addEventListener("click", (ev) => {
    if (ev.target === overlay) close();
  });
  document.addEventListener("keydown", onKeydown);
  window.addEventListener("hashchange", onHashChange);
  closeActiveLightbox = close;
  document.body.appendChild(overlay);
  show(index);
  closeBtn.focus();
}

export interface QueuedPhotoTile {
  id: string;
  url: string | null;
  filename: string;
  caption?: string | null;
  step_id?: string | null;
  size_bytes?: number;
  status: OfflineOpStatus;
  error?: string;
}

export interface PhotoGridOptions {
  steps?: ChecklistStep[];
  canRemove?: boolean;
  removingId?: string | null;
  onRemove?: (att: Attachment, button: HTMLButtonElement) => void;
  queued?: QueuedPhotoTile[];
  canRemoveQueued?: boolean;
  onRemoveQueued?: (id: string) => void;
}

function queuedStatusLabel(status: OfflineOpStatus): string {
  if (status === "failed") return "Failed";
  if (status === "sending") return "Sending…";
  return "Queued";
}

function queuedStatusClass(status: OfflineOpStatus): string {
  if (status === "failed") return "failed";
  if (status === "sending") return "sending";
  return "queued";
}

function renderQueuedPhotoTile(
  tile: QueuedPhotoTile,
  steps: ChecklistStep[],
  opts: PhotoGridOptions,
): HTMLElement {
  const statusClass = queuedStatusClass(tile.status);
  const caption = (tile.caption ?? "").trim();
  const badge = el(
    "span",
    { class: `photo-queued-badge photo-queued-badge-${statusClass}` },
    queuedStatusLabel(tile.status),
  );
  const thumb = tile.url
    ? el(
        "div",
        { class: "photo-queued-thumb" },
        el("img", {
          class: "photo-thumb",
          src: tile.url,
          alt: caption || tile.filename || "Queued photo",
          decoding: "async",
        }),
        badge,
      )
    : el(
        "div",
        { class: "photo-queued-thumb photo-queued-placeholder" },
        el("span", { class: "photo-queued-file" }, tile.filename || "Queued photo"),
        badge,
      );
  const info = el("figcaption", { class: "photo-info" });
  if (caption) info.appendChild(el("p", { class: "photo-caption" }, caption));
  const label = stepLabelFor(tile.step_id ?? null, steps);
  if (label) info.appendChild(el("span", { class: "photo-step-chip" }, label));
  const size = formatBytes(tile.size_bytes ?? 0);
  const meta = [tile.filename, size].filter(Boolean).join(" · ");
  if (meta) {
    info.appendChild(el("p", { class: "photo-queued-meta muted small" }, meta));
  }
  if (tile.status === "failed" && tile.error) {
    info.appendChild(el("p", { class: "photo-queued-error", role: "alert" }, tile.error));
  }
  if (opts.canRemoveQueued && opts.onRemoveQueued && tile.status !== "sending") {
    info.appendChild(
      el(
        "button",
        {
          type: "button",
          class: "btn btn-danger photo-remove photo-queued-remove",
          onclick: () => opts.onRemoveQueued?.(tile.id),
        },
        "Remove",
      ),
    );
  }
  return el(
    "figure",
    { class: `photo-tile photo-queued-tile photo-queued-tile-${statusClass}` },
    thumb,
    info,
  );
}

/** Thumbnail grid + shared lightbox, for the Photos card and step photos. */
export function photoGrid(attachments: Attachment[], opts: PhotoGridOptions = {}): HTMLElement {
  const steps = opts.steps ?? [];
  const list = sortOldestFirst(attachments);
  const queued = opts.queued ?? [];
  return el(
    "div",
    { class: "photo-grid" },
    list.map((att, i) => {
      const thumbBtn = el(
        "button",
        {
          type: "button",
          class: "photo-thumb-btn",
          "aria-label": `Open photo: ${photoAlt(att)}`,
          onclick: () => openLightbox(list, i, steps),
        },
        el("img", {
          class: "photo-thumb",
          src: attachmentFileUrl(att.id),
          alt: photoAlt(att),
          loading: "lazy",
          decoding: "async",
        }),
      );
      const info = el("figcaption", { class: "photo-info" });
      const cap = att.caption?.trim();
      if (cap) info.appendChild(el("p", { class: "photo-caption" }, cap));
      const label = stepLabelFor(att.step_id, steps);
      if (label) info.appendChild(el("span", { class: "photo-step-chip" }, label));
      info.appendChild(
        el(
          "p",
          { class: "photo-meta muted small" },
          `${uploaderName(att)} · ${formatDate(att.created_at)}`,
        ),
      );
      if (opts.canRemove && opts.onRemove) {
        const removing = opts.removingId === att.id;
        let removeBtn: HTMLButtonElement;
        removeBtn = el(
          "button",
          {
            type: "button",
            class: "btn btn-danger photo-remove",
            disabled: removing,
            onclick: () => opts.onRemove?.(att, removeBtn),
          },
          removing ? "Removing…" : "Remove",
        );
        info.appendChild(removeBtn);
      }
      return el("figure", { class: "photo-tile" }, thumbBtn, info);
    }),
    queued.map((tile) => renderQueuedPhotoTile(tile, steps, opts)),
  );
}

export interface PhotosCardOptions {
  item: WorkItem;
  onChanged?: () => void | Promise<void>;
  /** Receives a function that opens the upload form with an optional step preselected. */
  onReady?: (open: (stepId?: string | null) => void) => void;
}

interface QueuedPhotoView {
  op: OfflineOp;
  url: string | null;
  filename: string;
  caption: string;
  step_id: string | null;
  size_bytes: number;
}

export function photosCard(options: PhotosCardOptions): HTMLElement {
  const item = options.item;
  const steps = item.steps ?? [];
  const role = state.user?.role;
  const isClosed = item.state === "done" || item.state === "cancelled";
  const canModify = !isClosed && (role === "member" || role === "admin" || role === "manager");
  let attachments = sortOldestFirst(item.attachments ?? []);
  let queuedPhotos: QueuedPhotoView[] = [];
  let queuedRequestId = 0;
  let formOpen = false;
  let form: HTMLFormElement | null = null;
  let uploading = false;
  let removingId: string | null = null;

  const countEl = el("span", { class: "photos-count muted" });
  const errorSlot = el("div", { class: "photo-error" });
  const gridSlot = el("div", { class: "photo-grid-slot" });
  const formSlot = el("div", { class: "photo-form-slot" });
  const actionsSlot = el("div", { class: "photo-actions" });
  const addBtn = el(
    "button",
    { type: "button", class: "btn btn-primary photo-add-btn", onclick: () => openForm() },
    "Add photo",
  );

  const card = el(
    "section",
    { class: "card photos-card" },
    el("div", { class: "card-head" }, el("h2", null, "Photos"), countEl),
    errorSlot,
    isClosed ? el("p", { class: "card-note photo-closed-note" }, "Reopen to change photos") : null,
    gridSlot,
    formSlot,
    actionsSlot,
  );

  function setError(message: string): void {
    clear(errorSlot);
    if (message) errorSlot.appendChild(errorBox(message));
  }

  function notifyChanged(): void {
    try {
      const result = options.onChanged?.();
      if (result instanceof Promise) {
        void result.catch((err: unknown) => setError(errorText(err)));
      }
    } catch (err) {
      setError(errorText(err));
    }
  }

  function queuedPhotoOps(): OfflineOp[] {
    return currentUserOps().filter(
      (op) => op.type === "photo" && op.item_id === item.id,
    );
  }

  async function refreshQueued(): Promise<void> {
    const rid = ++queuedRequestId;
    const ops = queuedPhotoOps();
    pruneQueuedPhotoUrls(new Set(ops.map((op) => op.id)));
    const views = await Promise.all(
      ops.map(async (op): Promise<QueuedPhotoView> => {
        const payload = op.payload ?? {};
        const url = await queuedPhotoUrl(op.id);
        return {
          op,
          url,
          filename:
            typeof payload.filename === "string" && payload.filename
              ? payload.filename
              : "photo",
          caption: typeof payload.caption === "string" ? payload.caption : "",
          step_id:
            typeof payload.step_id === "string" && payload.step_id
              ? payload.step_id
              : null,
          size_bytes:
            typeof payload.size_bytes === "number" &&
            Number.isFinite(payload.size_bytes)
              ? payload.size_bytes
              : 0,
        };
      }),
    );
    if (rid !== queuedRequestId) return;
    queuedPhotos = views;
    renderCount();
    renderGrid();
  }

  function renderCount(): void {
    const total = attachments.length + queuedPhotos.length;
    const pending = queuedPhotos.filter((entry) => entry.op.status !== "failed").length;
    const failed = queuedPhotos.length - pending;
    const extra: string[] = [];
    if (pending > 0) extra.push(`${pending} queued`);
    if (failed > 0) extra.push(`${failed} failed`);
    countEl.textContent = extra.length
      ? `${plural(total, "photo")} · ${extra.join(" · ")}`
      : plural(total, "photo");
  }

  function renderGrid(): void {
    clear(gridSlot);
    if (attachments.length === 0 && queuedPhotos.length === 0) {
      gridSlot.appendChild(el("p", { class: "muted photo-empty" }, "No photos yet."));
      return;
    }
    gridSlot.appendChild(
      photoGrid(attachments, {
        steps,
        canRemove: canModify,
        removingId,
        onRemove: (att, button) => void removePhoto(att, button),
        queued: queuedPhotos.map((entry) => ({
          id: entry.op.id,
          url: entry.url,
          filename: entry.filename,
          caption: entry.caption,
          step_id: entry.step_id,
          size_bytes: entry.size_bytes,
          status: entry.op.status,
          error: entry.op.error,
        })),
        canRemoveQueued: canModify,
        onRemoveQueued: (opId) => void removeQueuedPhoto(opId),
      }),
    );
  }

  function renderActions(): void {
    clear(actionsSlot);
    if (canModify && !formOpen) {
      addBtn.disabled = false;
      addBtn.title = "";
      actionsSlot.appendChild(addBtn);
      if (offlineNow()) {
        actionsSlot.appendChild(
          el(
            "p",
            { class: "muted small photo-offline-note" },
            "Offline: new photos will be queued and uploaded when you reconnect.",
          ),
        );
      }
    }
  }

  let selectedFile: File | null = null;
  let preparedPhoto: PreparedPhoto | null = null;
  let prepareToken = 0;
  let preparePromise: Promise<PreparedPhoto | null> | null = null;
  let fileInfoEl: HTMLElement | null = null;

  function prepareSelected(file: File | null): void {
    const token = ++prepareToken;
    selectedFile = file;
    preparedPhoto = null;
    preparePromise = null;
    if (!fileInfoEl) return;
    if (!file) {
      fileInfoEl.textContent = "";
      return;
    }
    const fallback: PreparedPhoto = {
      file,
      filename: file.name || "photo",
      mime: normalizedPhotoType(file.type),
      size: file.size,
      resized: false,
      originalSize: file.size,
    };
    if (!PHOTO_TYPES.has(normalizedPhotoType(file.type))) {
      fileInfoEl.textContent = photoInfoText(fallback);
      return;
    }
    fileInfoEl.textContent = "Preparing photo…";
    preparePromise = preparePhotoForUpload(file, {
      maxDimension: PHOTO_RESIZE_MAX_DIMENSION,
      quality: PHOTO_RESIZE_QUALITY,
      maxBytes: PHOTO_MAX_BYTES,
    }).then((result) => {
      if (token !== prepareToken) return null;
      preparedPhoto = result;
      if (fileInfoEl) fileInfoEl.textContent = photoInfoText(result);
      return result;
    });
  }

  function closeForm(focusAdd = true): void {
    formOpen = false;
    uploading = false;
    prepareToken += 1;
    selectedFile = null;
    preparedPhoto = null;
    preparePromise = null;
    fileInfoEl = null;
    clear(formSlot);
    form = null;
    renderActions();
    if (focusAdd && canModify) addBtn.focus();
  }

  function openForm(stepId?: string | null): void {
    if (!canModify) return;
    if (formOpen && form) {
      if (stepId) {
        const sel = form.querySelector<HTMLSelectElement>(".photo-step-select");
        if (sel) sel.value = stepId;
      }
      form.querySelector<HTMLInputElement>(".photo-file")?.focus();
      return;
    }
    formOpen = true;
    setError("");
    form = buildForm(stepId ?? null);
    clear(formSlot);
    formSlot.appendChild(form);
    renderActions();
    form.querySelector<HTMLInputElement>(".photo-file")?.focus();
  }

  function buildForm(initialStepId: string | null = null): HTMLFormElement {
    selectedFile = null;
    preparedPhoto = null;
    preparePromise = null;
    prepareToken += 1;
    const fileInfo = el("span", {
      class: "muted small photo-file-info",
      role: "status",
      "aria-live": "polite",
    });
    fileInfoEl = fileInfo;
    const fileInput = el("input", {
      type: "file",
      class: "input photo-file",
      id: "photo-file",
      name: "file",
      onchange: () => {
        prepareSelected(fileInput.files?.[0] ?? null);
      },
    });
    fileInput.accept = PHOTO_ACCEPT;
    fileInput.setAttribute("capture", "environment");
    const captionInput = el("input", {
      type: "text",
      class: "input photo-caption-input",
      id: "photo-caption",
      name: "caption",
      maxLength: 200,
      placeholder: "Optional caption (max 200 characters)",
      autocomplete: "off",
    });
    let stepSelect: HTMLSelectElement | null = null;
    if (steps.length > 0) {
      stepSelect = el(
        "select",
        { class: "select photo-step-select", id: "photo-step", name: "step_id" },
        el("option", { value: "" }, "Whole item"),
        steps.map((step) =>
          el(
            "option",
            { value: step.id, selected: step.id === initialStepId },
            step.label,
          ),
        ),
      );
    }
    const submitBtn = el(
      "button",
      { type: "submit", class: "btn btn-primary photo-upload-btn" },
      offlineNow() ? "Queue photo" : "Upload photo",
    );
    const cancelBtn = el(
      "button",
      {
        type: "button",
        class: "btn btn-ghost photo-cancel-btn",
        onclick: () => closeForm(),
      },
      "Cancel",
    );
    const formEl = el(
      "form",
      {
        class: "photo-add-form",
        "aria-label": "Add photo",
        noValidate: true,
        onsubmit: (ev: Event) => {
          ev.preventDefault();
          void submit();
        },
      },
      el(
        "label",
        { class: "field photo-field", for: "photo-file" },
        el("span", { class: "field-label" }, "Photo file ", el("span", { class: "req" }, "*")),
        fileInput,
        el("span", { class: "muted small photo-hint" }, "JPEG, PNG, WebP or GIF · max 10 MB · large images are resized to 1920px"),
        fileInfo,
      ),
      el(
        "label",
        { class: "field photo-field", for: "photo-caption" },
        el("span", { class: "field-label" }, "Caption (optional)"),
        captionInput,
      ),
      stepSelect
        ? el(
            "label",
            { class: "field photo-field", for: "photo-step" },
            el("span", { class: "field-label" }, "Attach to"),
            stepSelect,
          )
        : null,
      offlineNow()
        ? el(
            "p",
            { class: "muted small photo-offline-note" },
            "You are offline. This photo is saved on this device and uploaded automatically when you reconnect.",
          )
        : null,
      el("div", { class: "photo-form-actions" }, submitBtn, cancelBtn),
    );
    return formEl;
  }

  async function submit(): Promise<void> {
    if (!form || uploading) return;
    if (!canModify) {
      setError(
        isClosed
          ? "This item is closed. Reopen to change photos."
          : "You cannot change photos for this item.",
      );
      return;
    }
    const fileInput = form.querySelector<HTMLInputElement>(".photo-file");
    const captionInput = form.querySelector<HTMLInputElement>(".photo-caption-input");
    const stepSel = form.querySelector<HTMLSelectElement>(".photo-step-select");
    const submitBtn = form.querySelector<HTMLButtonElement>(".photo-upload-btn");
    const cancelBtn = form.querySelector<HTMLButtonElement>(".photo-cancel-btn");
    if (!fileInput || !captionInput || !submitBtn || !cancelBtn) return;
    const file = fileInput.files?.[0] ?? null;
    if (!file) {
      setError("Choose an image file to upload.");
      fileInput.focus();
      return;
    }
    const caption = captionInput.value.trim();
    const existingCount =
      attachments.length +
      queuedPhotoOps().filter((op) => op.status !== "failed").length;
    const validation = validatePhotoChoice(file, caption, existingCount);
    if (validation) {
      setError(validation);
      return;
    }
    const stepId = stepSel?.value || null;
    setError("");
    uploading = true;
    submitBtn.disabled = true;
    submitBtn.textContent = "Preparing…";
    cancelBtn.disabled = true;
    fileInput.disabled = true;
    captionInput.disabled = true;
    if (stepSel) stepSel.disabled = true;
    try {
      let chosen: PreparedPhoto;
      if (preparedPhoto && selectedFile === file) {
        chosen = preparedPhoto;
      } else {
        if (!(preparePromise && selectedFile === file)) prepareSelected(file);
        chosen =
          (preparePromise && selectedFile === file ? await preparePromise : null) ?? {
            file,
            filename: file.name || "photo",
            mime: normalizedPhotoType(file.type),
            size: file.size,
            resized: false,
            originalSize: file.size,
          };
      }
      const preparedError = validatePreparedPhoto(chosen);
      if (preparedError) throw new Error(preparedError);
      const filename = chosen.filename;
      const uploadFile = chosen.file;
      submitBtn.textContent = offlineNow() ? "Queueing…" : "Uploading…";
      const enqueue = async (): Promise<void> => {
        await enqueueOfflinePhoto({
          item_id: item.id,
          file: uploadFile,
          filename,
          mime: chosen.mime,
          size_bytes: chosen.size,
          caption,
          step_id: stepId,
          label: `Photo: ${filename}`,
        });
      };
      if (offlineNow()) {
        await enqueue();
        uploading = false;
        closeForm(false);
        await refreshQueued();
        return;
      }
      try {
        const data = new FormData();
        data.append("file", uploadFile, filename);
        if (caption) data.append("caption", caption);
        if (stepId) data.append("step_id", stepId);
        const created = await apiUpload<Attachment>(
          `/api/items/${encodeURIComponent(item.id)}/attachments`,
          data,
        );
        attachments = sortOldestFirst([...attachments, created]);
        uploading = false;
        closeForm(false);
        renderCount();
        renderGrid();
        if (addBtn.isConnected) addBtn.focus();
        notifyChanged();
        return;
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 0)) throw err;
        await enqueue();
        uploading = false;
        closeForm(false);
        await refreshQueued();
      }
    } catch (err) {
      uploading = false;
      if (submitBtn.isConnected) {
        submitBtn.disabled = false;
        submitBtn.textContent = offlineNow() ? "Queue photo" : "Upload photo";
        cancelBtn.disabled = false;
        fileInput.disabled = false;
        captionInput.disabled = false;
        if (stepSel) stepSel.disabled = false;
      }
      setError(errorText(err));
    }
  }

  async function removeQueuedPhoto(opId: string): Promise<void> {
    if (!canModify) return;
    const op = currentUserOps().find((entry) => entry.id === opId);
    if (!op) return;
    if (op.status === "sending") {
      setError("This photo is already sending. Wait for it to finish, then try again.");
      return;
    }
    const prompt =
      op.status === "failed"
        ? "Remove this failed queued photo?"
        : "Remove this queued photo? It will not be uploaded.";
    if (!window.confirm(prompt)) return;
    setError("");
    try {
      const removed = await removeOfflineOp(opId);
      if (!removed) {
        setError("Could not remove the queued photo. It may be sending already.");
        return;
      }
      revokeQueuedPhotoUrl(opId);
      await refreshQueued();
    } catch (err) {
      setError(errorText(err));
    }
  }

  async function removePhoto(att: Attachment, button: HTMLButtonElement): Promise<void> {
    if (!canModify || removingId) return;
    if (!window.confirm("Remove this photo?")) return;
    removingId = att.id;
    setError("");
    for (const btn of Array.from(card.querySelectorAll<HTMLButtonElement>(".photo-remove"))) {
      btn.disabled = true;
      if (btn === button) btn.textContent = "Removing…";
    }
    try {
      await api<{ ok: boolean }>("DELETE", `/api/attachments/${encodeURIComponent(att.id)}`);
      attachments = attachments.filter((a) => a.id !== att.id);
      removingId = null;
      renderCount();
      renderGrid();
      notifyChanged();
    } catch (err) {
      removingId = null;
      button.textContent = "Remove";
      for (const btn of Array.from(card.querySelectorAll<HTMLButtonElement>(".photo-remove"))) {
        btn.disabled = false;
      }
      setError(errorText(err));
    }
  }

  renderCount();
  renderGrid();
  renderActions();
  void refreshQueued();
  options.onReady?.((stepId) => openForm(stepId ?? null));
  return card;
}
