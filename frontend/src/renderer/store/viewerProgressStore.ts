import { defineStore } from "pinia";
import { getListeningRecord, positionConflicts, saveListeningRecord, sharedBookId } from "../lib/listeningState";

export type SharedReadingPosition = { segment_uid: string; updated_at: string };

const VIEWER_PROGRESS_SCHEMA_VERSION = 2;

export type BookReadingProgress = {
  schemaVersion?: number;
  kind?: "segment" | "path";
  path: string;
  segmentNo?: number;
  segmentUid?: string;
  updatedAt: string;
};

function normalizeEntry(raw?: Partial<BookReadingProgress> | null): BookReadingProgress | null {
  const path = String(raw?.path ?? "").trim();
  const segmentUid =
    typeof raw?.segmentUid === "string" && raw.segmentUid.trim()
      ? raw.segmentUid.trim()
      : undefined;
  if (!path && !segmentUid) return null;
  const kind = segmentUid ? "segment" : "path";

  return {
    schemaVersion: VIEWER_PROGRESS_SCHEMA_VERSION,
    kind,
    path,
    segmentNo:
      typeof raw?.segmentNo === "number" && Number.isFinite(raw.segmentNo)
        ? Math.max(1, Math.round(raw.segmentNo))
        : undefined,
    segmentUid,
    updatedAt:
      typeof raw?.updatedAt === "string" && raw.updatedAt.trim()
        ? raw.updatedAt
        : new Date().toISOString(),
  };
}

export const useViewerProgressStore = defineStore("viewer-progress", () => {
  function getBookProgress(bookId: string): BookReadingProgress | null {
    const layout = getListeningRecord<BookReadingProgress>(bookId, "reading/position");
    const reading = getListeningRecord<SharedReadingPosition>(bookId, "reading/current");
    if (reading && (!layout || Date.parse(reading.updated_at) > Date.parse(layout.updatedAt)) && reading.segment_uid !== layout?.segmentUid) {
      return { path: "", segmentUid: reading.segment_uid, updatedAt: reading.updated_at };
    }
    return layout;
  }

  function updateBookProgress(bookId: string, patch: Partial<BookReadingProgress>) {
    const normalizedBookId = String(bookId || "").trim();
    if (!normalizedBookId) return;
    if (positionConflicts.value.some(conflict => conflict.kind === "reading" && conflict.book_id === sharedBookId(normalizedBookId))) return;

    const nextEntry = normalizeEntry({
      ...getBookProgress(normalizedBookId),
      ...patch,
      updatedAt: new Date().toISOString(),
    });
    if (!nextEntry) return;
    const currentEntry = getBookProgress(normalizedBookId);
    if (
      currentEntry
      && currentEntry.kind === nextEntry.kind
      && currentEntry.path === nextEntry.path
      && currentEntry.segmentNo === nextEntry.segmentNo
      && currentEntry.segmentUid === nextEntry.segmentUid
    ) {
      return;
    }

    void saveListeningRecord(normalizedBookId, "reading/position", nextEntry);
    const shared = getListeningRecord<SharedReadingPosition>(normalizedBookId, "reading/current");
    if (nextEntry.segmentUid && shared?.segment_uid !== nextEntry.segmentUid) {
      void saveListeningRecord(normalizedBookId, "reading/current", { segment_uid: nextEntry.segmentUid });
    }
  }

  function clearBookProgress(bookId: string) {
    void saveListeningRecord(bookId, "reading/position", {}, { deleted: true });
    void saveListeningRecord(bookId, "reading/current", {}, { deleted: true });
  }

  return {
    clearBookProgress,
    getBookProgress,
    updateBookProgress,
  };
});
