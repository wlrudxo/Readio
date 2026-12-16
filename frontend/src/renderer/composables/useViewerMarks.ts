import { t } from "../i18n";
import { computed, type Ref } from "vue";
import type { ScrapCategory, ViewerBookmark } from "../lib/api";
import { normalizeViewerSegmentNo, resolveReaderSegmentNosForUids, type ReaderSegmentLocationIndex } from "../lib/readerLocation";
import type { ToastType } from "../store/toastStore";
import { useViewerBookmarks } from "./useViewerBookmarks";
import { useViewerScraps } from "./useViewerScraps";

type UseViewerMarksOptions = {
  bookId: Ref<string>;
  segmentLocationIndex: Ref<ReaderSegmentLocationIndex>;
  findSegmentText: (segmentNo: number) => string;
  /** The player's current sentence and the time inside it, for position bookmarks. */
  playback: { currentSegmentNo: number | null; segmentRelativeTimeSec: number };
  toastStore: { pushToast: (input: { type?: ToastType; message: string; durationMs?: number }) => string };
  positionLog: { error: (event: string, payload?: Record<string, unknown>) => void };
  setSelectedSegmentNo: (segmentNo: number) => void;
  focusLocation: (input: { path: string; segmentNo: number; segmentUid: string; preserveProgress: boolean; source: "selection" }) => void;
};

/** Position bookmarks (the player's bookmark button) and scraps (the sentence menu) of the open book. */
export function useViewerMarks(options: UseViewerMarksOptions) {
  const { bookmarks, bookmarkedSegmentUids, loadingBookmarks, addBookmark, findBookmarkBySegmentUid, removeBookmark } =
    useViewerBookmarks({ bookId: options.bookId });
  const { scraps, scrappedSegmentUids, loadingScraps, findScrapBySegmentUid, saveScrap, updateScrap, removeScrap } =
    useViewerScraps({ bookId: options.bookId });
  const bookmarkedSegmentNos = computed(() => resolveReaderSegmentNosForUids(bookmarkedSegmentUids.value, options.segmentLocationIndex.value));
  const scrappedSegmentNos = computed(() => resolveReaderSegmentNosForUids(scrappedSegmentUids.value, options.segmentLocationIndex.value));

  function failed(error: unknown, fallback: string) {
    console.error(error);
    options.toastStore.pushToast({ type: "error", message: error instanceof Error ? error.message : fallback, durationMs: 2600 });
  }

  async function toggleBookmarkForSegment(segmentNo: number) {
    const normalizedSegmentNo = normalizeViewerSegmentNo(segmentNo);
    if (normalizedSegmentNo === null) return;
    const segmentLocation = options.segmentLocationIndex.value.byNo.get(normalizedSegmentNo);
    if (!segmentLocation?.segmentUid) {
      options.toastStore.pushToast({ type: "error", message: t("marks.couldNotLocateBookmark"), durationMs: 2600 });
      return;
    }
    const existingBookmark = findBookmarkBySegmentUid(segmentLocation.segmentUid);
    try {
      if (existingBookmark) {
        await removeBookmark(existingBookmark.id);
        options.toastStore.pushToast({ type: "success", message: t("marks.bookmarkRemoved"), durationMs: 1600 });
        return;
      }
      const playing = options.playback.currentSegmentNo === segmentLocation.segmentNo;
      await addBookmark({
        segment_uid: segmentLocation.segmentUid,
        text: options.findSegmentText(segmentLocation.segmentNo),
        offset_ms: playing ? Math.round(options.playback.segmentRelativeTimeSec * 1000) : 0,
      }, { path: segmentLocation.path, segmentNo: segmentLocation.segmentNo, segmentUid: segmentLocation.segmentUid });
      options.toastStore.pushToast({ type: "success", message: t("marks.bookmarkAdded"), durationMs: 1600 });
    } catch (error) {
      failed(error, t("marks.bookmarkUpdateFailed"));
    }
  }

  /** Moves the reader to a bookmark's or scrap's sentence; a sentence missing from this version is only logged. */
  function selectMark(mark: ViewerBookmark) {
    const resolvedLocation = mark.resolved_location;
    if (resolvedLocation?.stale) {
      options.positionLog.error("bookmark-location-stale", { bookmarkId: mark.id, segmentUid: mark.segment_uid, reason: resolvedLocation.reason });
      options.toastStore.pushToast({ type: "error", message: t("marks.sentenceMissingInCurrentDocument"), durationMs: 2600 });
      return;
    }
    const segmentNo = normalizeViewerSegmentNo(resolvedLocation?.segment_no);
    if (!resolvedLocation?.path || segmentNo === null) {
      options.positionLog.error("bookmark-location-unresolved", {
        bookmarkId: mark.id, segmentUid: mark.segment_uid, resolvedSegmentNo: resolvedLocation?.segment_no ?? null,
      });
      return;
    }
    options.setSelectedSegmentNo(segmentNo);
    options.focusLocation({
      path: String(resolvedLocation.path),
      segmentNo,
      segmentUid: String(resolvedLocation.segment_uid || mark.segment_uid || "").trim() || mark.segment_uid,
      preserveProgress: false,
      source: "selection",
    });
  }

  async function removeBookmarkWithToast(bookmarkId: string) {
    try {
      await removeBookmark(bookmarkId);
      options.toastStore.pushToast({ type: "success", message: t("marks.bookmarkRemoved"), durationMs: 1800 });
    } catch (error) {
      failed(error, t("marks.bookmarkRemovalFailed"));
    }
  }

  async function updateScrapWithToast(scrapId: string, category: ScrapCategory, note: string) {
    try { await updateScrap(scrapId, category, note); } catch (error) { failed(error, t("marks.clipUpdateFailed")); }
  }

  async function removeScrapWithToast(scrapId: string) {
    try { await removeScrap(scrapId); } catch (error) { failed(error, t("marks.clipRemovalFailed")); }
  }

  return {
    bookmarks,
    bookmarkedSegmentNos,
    loadingBookmarks,
    scraps,
    scrappedSegmentNos,
    loadingScraps,
    findScrapBySegmentUid,
    saveScrap,
    removeScrap,
    toggleBookmarkForSegment,
    selectMark,
    removeBookmark: removeBookmarkWithToast,
    updateScrap: updateScrapWithToast,
    removeScrapFromList: removeScrapWithToast,
  };
}
