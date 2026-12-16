import { t, type UiMessage } from "../i18n";
import { reactive, ref } from "vue";
import { fetchJson } from "./api";

type RecordValue = Record<string, unknown>;
type Records = Record<string, RecordValue>;
const books = reactive(new Map<string, Records>());
const loading = new Map<string, Promise<void>>();
// A different window can commit a local write or merge a snapshot before our next sync.
const changes = new window.BroadcastChannel("listening-changes");
const stale = new Set<string>();
function invalidate(ids: string[]) {
  for (const id of ids) if (books.has(id)) stale.add(id);
}
changes.onmessage = ({ data }: MessageEvent<string[]>) => invalidate(data);
const pending = new Set<Promise<unknown>>();
const failedWrites = new Map<string, () => Promise<unknown>>();
const writeVersions = new Map<string, symbol>();
const writeQueues = new Map<string, Promise<unknown>>();
const lastWriteMs = new Map<string, number>();
export const listeningSaveError = ref("");
export const syncStatus = ref<"idle" | "syncing" | "synced" | "error">("idle");
export const syncError = ref("");
export const syncRevision = ref(0);
/** A newer position from another device on a different sentence, waiting for the user's choice. */
export type PositionConflict = { book_id: string; kind: "playback" | "reading"; current_ui: UiMessage; cloud_ui: UiMessage; value: RecordValue; updated_at: string };
type SyncResult = { status: "synced" | "error"; message?: string; conflicts?: PositionConflict[]; changed_book_ids: string[] };
export const positionConflicts = ref<PositionConflict[]>([]);
let syncing: Promise<void> | null = null;
let choosing: { key: string; done: Promise<void> } | null = null;

async function applySyncResult(result: SyncResult, refreshedId?: string) {
  if (result.changed_book_ids.length) changes.postMessage(result.changed_book_ids);
  invalidate(result.changed_book_ids);
  if (refreshedId) stale.delete(refreshedId);
  await Promise.all([...stale].filter(id => !loading.has(id)).map(refreshBookRecords));
  syncStatus.value = result.status;
  syncError.value = result.message ?? "";
  if (result.status !== "synced") return;
  positionConflicts.value = result.conflicts ?? [];
  syncRevision.value += 1;
}

/** Projects and their packages share listening state under the project's book id. */
export function sharedBookId(entryId: string) {
  return entryId.startsWith("package:") ? entryId.slice("package:".length) : entryId;
}

async function refreshBookRecords(bookId: string) {
  stale.delete(bookId);
  try {
    const result = await fetchJson<{ records: Records }>(`/books/${encodeURIComponent(bookId)}/listening-state`);
    books.set(bookId, result.records);
  } catch (error) {
    stale.add(bookId);
    throw error;
  }
}

export async function choosePosition(conflict: PositionConflict, keep: "current" | "cloud") {
  const key = `${conflict.book_id}/${conflict.kind === "reading" ? "reading/current" : "playback/position"}`;
  const done = commitChoice(conflict, keep, key);
  choosing = { key, done };
  try { await done; } finally { choosing = null; }
}

async function commitChoice(conflict: PositionConflict, keep: "current" | "cloud", key: string) {
  if (syncing) await syncing;
  const previous = writeQueues.get(key);
  if (previous) await previous;
  const retry = failedWrites.get(key);
  if (retry) await retry();
  const result = await fetchJson<SyncResult & ({ status: "synced"; records: Records } | { status: "error" })>("/listening/position-choice", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ book_id: conflict.book_id, kind: conflict.kind, keep, value: conflict.value, updated_at: conflict.updated_at }),
  });
  if (result.status === "synced") {
    books.set(conflict.book_id, result.records);
    changes.postMessage([conflict.book_id]);
  }
  await applySyncResult(result, result.status === "synced" ? conflict.book_id : undefined);
  if (result.status === "error") throw new Error(result.message ?? t("positionConflictDialog.couldNotSavePosition"));
}

export async function syncListeningState() {
  if (choosing) await choosing.done.catch(() => undefined);
  if (syncing) return syncing;
  syncing = (async () => {
    syncStatus.value = "syncing";
    try {
      await Promise.resolve(); // Let background/close handlers enqueue their final save.
      while (pending.size) await Promise.allSettled([...pending]);
      for (const retry of [...failedWrites.values()]) await retry();
      while (pending.size) await Promise.all([...pending]);
      const result = await fetchJson<SyncResult>("/listening/sync", { method: "POST", keepalive: true });
      await applySyncResult(result);
    } catch (error) {
      syncStatus.value = "error";
      syncError.value = error instanceof Error ? error.message : String(error);
    } finally {
      syncing = null;
    }
  })();
  return syncing;
}

export async function loadListeningState(entryId: string, refresh = false) {
  const bookId = sharedBookId(entryId);
  if (loading.has(bookId)) return loading.get(bookId);
  if (books.has(bookId) && !refresh && !stale.has(bookId)) return;
  const request = (async () => {
    await syncListeningState();
    await refreshBookRecords(bookId);
  })();
  loading.set(bookId, request);
  try { await request; } finally { loading.delete(bookId); }
}

export function getListeningRecord<T>(bookId: string, key: string): T | null {
  return (books.get(sharedBookId(bookId))?.[key] as T | undefined) ?? null;
}

function applyLocalRecord(bookId: string, key: string, record: RecordValue | null) {
  const id = sharedBookId(bookId);
  const current = books.get(id) ?? {};
  if (record) current[key] = record;
  else delete current[key];
  books.set(id, current);
}

export function saveListeningRecord(bookId: string, key: string, value: object, options: { deleted?: boolean } = {}): Promise<{ record: RecordValue | null }> {
  const writeKey = `${sharedBookId(bookId)}/${key}`;
  // A later player action must advance past the confirmed timestamp, even on a slow clock.
  if (choosing?.key === writeKey) {
    const next = { ...value };
    return choosing.done.catch(() => undefined).then(() => saveListeningRecord(bookId, key, next, options));
  }
  const previous = books.get(sharedBookId(bookId))?.[key]?.updated_at;
  // Advance past both in-flight intents and the position loaded from a faster device.
  const stamp = Math.max(Date.now(), (lastWriteMs.get(writeKey) ?? 0) + 1,
    typeof previous === "string" ? Date.parse(previous) + 1 : 0);
  lastWriteMs.set(writeKey, stamp);
  const updatedAt = new Date(stamp).toISOString();
  applyLocalRecord(bookId, key, options.deleted ? null : { ...value, updated_at: updatedAt });
  const version = Symbol();
  writeVersions.set(writeKey, version);
  const body = JSON.stringify({ value, updated_at: updatedAt, deleted: options.deleted ?? false });
  function send(retry = false) {
    const previous = writeQueues.get(writeKey) ?? Promise.resolve();
    const request = previous.catch(() => undefined).then(() => {
      // A queued retry must never resend an intent superseded while it waited.
      if (retry && writeVersions.get(writeKey) !== version) return { record: null };
      return fetchJson<{ record: RecordValue | null }>(`/books/${encodeURIComponent(bookId)}/listening-state/${key}`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, keepalive: true, body,
      });
    });
    writeQueues.set(writeKey, request);
    pending.add(request);
    void request.then((result) => {
      if (writeVersions.get(writeKey) === version) {
        failedWrites.delete(writeKey);
        applyLocalRecord(bookId, key, result.record);
        changes.postMessage([sharedBookId(bookId)]);
        writeVersions.delete(writeKey);
      }
      if (!failedWrites.size) listeningSaveError.value = "";
    }, (error) => {
      listeningSaveError.value = error instanceof Error ? error.message : String(error);
      if (writeVersions.get(writeKey) === version) failedWrites.set(writeKey, () => send(true));
    }).finally(() => {
      pending.delete(request);
      if (writeQueues.get(writeKey) === request) writeQueues.delete(writeKey);
    });
    return request;
  }
  return send();
}

window.addEventListener("pagehide", () => { void syncListeningState(); });
document.addEventListener("visibilitychange", () => {
  if (document.hidden) void syncListeningState();
});
