import { api, apiUpload, ApiError } from "./api.js";
import { state } from "./state.js";

export type OfflineOpType = "step" | "transition" | "photo";
export type OfflineOpStatus = "queued" | "sending" | "failed";

export interface OfflineOpInput {
  type: OfflineOpType;
  item_id: string;
  payload: Record<string, unknown>;
  label: string;
}

export interface OfflineOp extends OfflineOpInput {
  id: string;
  client_event_id: string;
  created_at: string;
  status: OfflineOpStatus;
  error?: string;
  user_id?: string;
}

export interface FlushResult {
  synced: string[];
  failed: string[];
}

export interface OfflinePhotoInput {
  item_id: string;
  file: Blob;
  filename: string;
  mime: string;
  size_bytes: number;
  caption?: string;
  step_id?: string | null;
  label?: string;
}

const DB_NAME = "workdata-offline";
const DB_VERSION = 2;
const STORE = "queue";
const PHOTO_STORE = "photos";
const LS_KEY = "workdata.offline.queue.v1";

let dbHolder: IDBDatabase | null | undefined;
let dbPromise: Promise<IDBDatabase | null> | null = null;
let cache: OfflineOp[] = [];
let loaded = false;
let loadPromise: Promise<void> | null = null;
let flushing: Promise<FlushResult> | null = null;
let lastStamp = 0;
const listeners = new Set<(ops: OfflineOp[]) => void>();

function newId(prefix: string): string {
  const rand =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}_${rand}`;
}

function nextCreatedAt(): string {
  const now = Date.now();
  const ms = now > lastStamp ? now : lastStamp + 1;
  lastStamp = ms;
  return new Date(ms).toISOString();
}

function sortOps(ops: OfflineOp[]): OfflineOp[] {
  return ops
    .slice()
    .sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id));
}

function emit(): void {
  const snapshot = cache.slice();
  for (const listener of listeners) listener(snapshot);
  if (typeof window !== "undefined") {
    window.dispatchEvent(
      new CustomEvent("workdata:queue-change", {
        detail: { ops: snapshot, flushing: flushing !== null },
      }),
    );
  }
}

function setCache(ops: OfflineOp[]): void {
  cache = sortOps(ops);
  for (const op of cache) {
    const ms = Date.parse(op.created_at);
    if (Number.isFinite(ms) && ms > lastStamp) lastStamp = ms;
  }
  loaded = true;
  emit();
}

function openDb(): Promise<IDBDatabase | null> {
  if (dbPromise) return dbPromise;
  if (typeof indexedDB === "undefined") {
    dbPromise = Promise.resolve(null);
    return dbPromise;
  }
  dbPromise = new Promise((resolve) => {
    try {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains(STORE)) {
          db.createObjectStore(STORE, { keyPath: "id" });
        }
        if (!db.objectStoreNames.contains(PHOTO_STORE)) {
          db.createObjectStore(PHOTO_STORE);
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => resolve(null);
      request.onblocked = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
  return dbPromise;
}

async function getDb(): Promise<IDBDatabase | null> {
  if (dbHolder !== undefined) return dbHolder;
  dbHolder = await openDb();
  return dbHolder;
}

function requestPromise<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("IndexedDB error"));
  });
}

function transactionDone(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error ?? new Error("IndexedDB error"));
    tx.onabort = () => reject(tx.error ?? new Error("IndexedDB aborted"));
  });
}

function readLocal(): OfflineOp[] {
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (entry): entry is OfflineOp =>
        Boolean(entry) &&
        typeof entry === "object" &&
        typeof (entry as OfflineOp).id === "string" &&
        typeof (entry as OfflineOp).item_id === "string",
    );
  } catch {
    return [];
  }
}

function writeLocal(ops: OfflineOp[]): void {
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(ops));
  } catch {
    // Storage full or unavailable; keep in-memory cache for this session.
  }
}

async function idbList(): Promise<OfflineOp[] | null> {
  const db = await getDb();
  if (!db) return null;
  try {
    const tx = db.transaction(STORE, "readonly");
    const result = await requestPromise(tx.objectStore(STORE).getAll());
    return Array.isArray(result) ? (result as OfflineOp[]) : [];
  } catch {
    dbHolder = null;
    return null;
  }
}

async function idbPut(op: OfflineOp): Promise<boolean> {
  const db = await getDb();
  if (!db) return false;
  try {
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).put(op);
    await transactionDone(tx);
    return true;
  } catch {
    dbHolder = null;
    return false;
  }
}

async function idbDelete(id: string): Promise<boolean> {
  const db = await getDb();
  if (!db) return false;
  try {
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).delete(id);
    await transactionDone(tx);
    return true;
  } catch {
    dbHolder = null;
    return false;
  }
}

async function idbPutPhoto(id: string, blob: Blob): Promise<boolean> {
  const db = await getDb();
  if (!db) return false;
  try {
    const tx = db.transaction(PHOTO_STORE, "readwrite");
    tx.objectStore(PHOTO_STORE).put(blob, id);
    await transactionDone(tx);
    return true;
  } catch {
    dbHolder = null;
    return false;
  }
}

async function idbDeletePhoto(id: string): Promise<void> {
  const db = await getDb();
  if (!db) return;
  try {
    const tx = db.transaction(PHOTO_STORE, "readwrite");
    tx.objectStore(PHOTO_STORE).delete(id);
    await transactionDone(tx);
  } catch {
    dbHolder = null;
  }
}

export async function getQueuedPhotoBlob(id: string): Promise<Blob | null> {
  const db = await getDb();
  if (!db) return null;
  try {
    const tx = db.transaction(PHOTO_STORE, "readonly");
    const result = await requestPromise(tx.objectStore(PHOTO_STORE).get(id));
    return result instanceof Blob ? result : null;
  } catch {
    dbHolder = null;
    return null;
  }
}

async function storageList(): Promise<OfflineOp[]> {
  const idbOps = await idbList();
  if (idbOps !== null) return idbOps;
  return readLocal();
}

async function persistPut(op: OfflineOp): Promise<void> {
  const ok = await idbPut(op);
  const next = sortOps([...cache.filter((entry) => entry.id !== op.id), op]);
  if (!ok) writeLocal(next);
  cache = next;
  emit();
}

async function persistDelete(id: string): Promise<void> {
  const ok = await idbDelete(id);
  const next = cache.filter((entry) => entry.id !== id);
  if (!ok) writeLocal(next);
  cache = next;
  emit();
}

async function ensureLoaded(): Promise<void> {
  if (loaded) return;
  if (!loadPromise) {
    loadPromise = (async () => {
      const ops = await storageList();
      setCache(ops);
    })();
  }
  await loadPromise;
}

export async function loadOfflineQueue(): Promise<OfflineOp[]> {
  await ensureLoaded();
  return cache.slice();
}

export function getOfflineOps(): OfflineOp[] {
  return cache.slice();
}

export function currentUserOps(): OfflineOp[] {
  const userId = state.user?.id ?? "";
  return cache.filter((op) => !op.user_id || !userId || op.user_id === userId);
}

export function subscribeOfflineQueue(listener: (ops: OfflineOp[]) => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function isFlushingOfflineQueue(): boolean {
  return flushing !== null;
}

export async function enqueueOfflineOp(input: OfflineOpInput): Promise<OfflineOp> {
  await ensureLoaded();
  const now = nextCreatedAt();
  const op: OfflineOp = {
    id: newId("q"),
    client_event_id: newId("ce"),
    type: input.type,
    item_id: input.item_id,
    payload: input.payload,
    label: input.label,
    created_at: now,
    status: "queued",
    user_id: state.user?.id ?? "",
  };
  await persistPut(op);
  return op;
}

export async function enqueueOfflinePhoto(
  input: OfflinePhotoInput,
): Promise<OfflineOp> {
  await ensureLoaded();
  const now = nextCreatedAt();
  const id = newId("q");
  const stepId = (input.step_id ?? "").trim() || null;
  const caption = (input.caption ?? "").trim();
  const op: OfflineOp = {
    id,
    client_event_id: newId("ce"),
    type: "photo",
    item_id: input.item_id,
    payload: {
      step_id: stepId,
      caption: caption || null,
      filename: input.filename,
      mime: input.mime,
      size_bytes: input.size_bytes,
    },
    label: input.label ?? `Photo: ${input.filename}`,
    created_at: now,
    status: "queued",
    user_id: state.user?.id ?? "",
  };
  const stored = await idbPutPhoto(id, input.file);
  if (!stored) {
    throw new Error(
      "Could not store the photo offline on this device (storage may be unavailable or full). Try again when online.",
    );
  }
  const persisted = await idbPut(op);
  if (!persisted) {
    await idbDeletePhoto(id);
    throw new Error("Could not save the queued photo on this device.");
  }
  setCache([...cache, op]);
  return op;
}

export async function removeOfflineOp(opId: string): Promise<boolean> {
  await ensureLoaded();
  const op = cache.find((entry) => entry.id === opId) ?? null;
  if (!op || op.status === "sending" || !matchesUser(op)) return false;
  if (op.type === "photo") await idbDeletePhoto(opId);
  await persistDelete(opId);
  return true;
}

function matchesUser(op: OfflineOp): boolean {
  const userId = state.user?.id ?? "";
  return !op.user_id || !userId || op.user_id === userId;
}

function isPermanentStatus(status: number): boolean {
  if (status === 401 || status === 408 || status === 429) return false;
  return status >= 400 && status < 500;
}

function replaceInCache(op: OfflineOp): void {
  cache = sortOps(cache.map((entry) => (entry.id === op.id ? op : entry)));
  emit();
}

async function removeOp(op: OfflineOp, synced: Set<string>): Promise<void> {
  if (op.type === "photo") await idbDeletePhoto(op.id);
  await persistDelete(op.id);
  synced.add(op.item_id);
}

async function failOp(op: OfflineOp, message: string, failed: Set<string>): Promise<void> {
  const failedOp: OfflineOp = { ...op, status: "failed", error: message };
  await persistPut(failedOp);
  failed.add(op.item_id);
}

async function doFlush(options: { retryFailed?: boolean }): Promise<FlushResult> {
  await ensureLoaded();
  const synced = new Set<string>();
  const failed = new Set<string>();

  if (options.retryFailed) {
    const failedOps = cache.filter((op) => op.status === "failed" && matchesUser(op));
    if (failedOps.length > 0) {
      cache = sortOps(
        cache.map((op) => {
          if (op.status !== "failed" || !matchesUser(op)) return op;
          const next: OfflineOp = { ...op, status: "queued" };
          delete next.error;
          return next;
        }),
      );
      emit();
      for (const failedOp of failedOps) {
        const resetOp = cache.find((entry) => entry.id === failedOp.id);
        if (!resetOp || resetOp.status !== "queued") continue;
        const ok = await idbPut(resetOp);
        if (!ok) writeLocal(cache);
      }
    }
  }

  if (typeof navigator !== "undefined" && navigator.onLine === false) {
    return { synced: [], failed: [] };
  }

  const snapshot = cache.slice();
  for (const original of snapshot) {
    if (typeof navigator !== "undefined" && navigator.onLine === false) break;
    const current = cache.find((entry) => entry.id === original.id);
    if (!current || current.status === "failed" || !matchesUser(current)) continue;
    replaceInCache({ ...current, status: "sending" });
    try {
      if (current.type === "step") {
        const stepId = String(current.payload.step_id ?? "");
        await api(
          "POST",
          `/api/items/${encodeURIComponent(current.item_id)}/steps/${encodeURIComponent(stepId)}`,
          {
            done: Boolean(current.payload.done),
            client_event_id: current.client_event_id,
          },
        );
      } else if (current.type === "photo") {
        const blob = await getQueuedPhotoBlob(current.id);
        if (!blob) {
          await failOp(
            current,
            "Queued photo data is missing. Remove it and add the photo again.",
            failed,
          );
          continue;
        }
        const filename = String(current.payload.filename ?? "photo");
        const caption =
          typeof current.payload.caption === "string" ? current.payload.caption : "";
        const stepId =
          typeof current.payload.step_id === "string" ? current.payload.step_id : "";
        const data = new FormData();
        data.append("file", blob, filename);
        if (caption) data.append("caption", caption);
        if (stepId) data.append("step_id", stepId);
        await apiUpload(
          `/api/items/${encodeURIComponent(current.item_id)}/attachments`,
          data,
        );
      } else {
        await api(
          "POST",
          `/api/items/${encodeURIComponent(current.item_id)}/transition`,
          { ...current.payload, client_event_id: current.client_event_id },
        );
      }
      await removeOp(current, synced);
    } catch (err) {
      if (err instanceof ApiError && isPermanentStatus(err.status)) {
        await failOp(current, err.message, failed);
      } else {
        const requeued: OfflineOp = { ...current, status: "queued" };
        delete requeued.error;
        const next = sortOps(cache.map((entry) => (entry.id === current.id ? requeued : entry)));
        cache = next;
        emit();
        break;
      }
    }
  }

  if (typeof window !== "undefined") {
    for (const itemId of new Set([...synced, ...failed])) {
      window.dispatchEvent(
        new CustomEvent("workdata:item-synced", {
          detail: { itemId, ok: synced.has(itemId) && !failed.has(itemId) },
        }),
      );
    }
  }
  return { synced: [...synced], failed: [...failed] };
}

export async function flushOfflineQueue(
  options: { retryFailed?: boolean } = {},
): Promise<FlushResult> {
  if (flushing) return flushing;
  flushing = doFlush(options);
  try {
    return await flushing;
  } finally {
    flushing = null;
    emit();
  }
}
