import { t } from "../i18n";
import { computed, ref, watch, type Ref } from "vue";
import {
  addViewerBookmark,
  deleteViewerBookmark,
  getViewerBookmarks,
  type ViewerBookmark,
  type ViewerBookmarkPayload,
} from "../lib/api";

import { loadListeningState, syncListeningState, syncRevision } from "../lib/listeningState";

type OptimisticBookmarkLocation = {
  path: string;
  segmentNo: number;
  segmentUid: string;
  blockIndex?: number | null;
};

export function useViewerBookmarks(options: { bookId: Ref<string> }) {
  const bookmarks = ref<ViewerBookmark[]>([]);
  const loadingBookmarks = ref(false);
  const bookmarkError = ref("");

  const bookmarkedSegmentUids = computed(() => {
    return new Set(
      bookmarks.value
        .map((item) => String(item.segment_uid || "").trim())
        .filter(Boolean),
    );
  });

  function findBookmarkBySegmentUid(segmentUid: string | null | undefined) {
    const normalizedSegmentUid = String(segmentUid || "").trim();
    if (!normalizedSegmentUid) return null;
    return bookmarks.value.find((item) => item.segment_uid === normalizedSegmentUid) ?? null;
  }

  async function loadBookmarks() {
    if (!options.bookId.value) {
      bookmarks.value = [];
      return;
    }
    loadingBookmarks.value = true;
    bookmarkError.value = "";
    try {
      const bookId = options.bookId.value;
      await loadListeningState(bookId);
      const payload = await getViewerBookmarks(bookId);
      if (options.bookId.value === bookId) bookmarks.value = payload.items;
    } catch (error) {
      console.error(error);
      bookmarkError.value = error instanceof Error ? error.message : t("bookmarks.couldNotLoadBookmarks");
    } finally {
      loadingBookmarks.value = false;
    }
  }

  function buildOptimisticBookmark(payload: ViewerBookmarkPayload, location: OptimisticBookmarkLocation): ViewerBookmark {
    return {
      id: `pending_${String(payload.segment_uid).slice(0, 12)}_${Date.now()}`,
      segment_uid: payload.segment_uid,
      resolved_location: {
        stale: false,
        reason: null,
        path: location.path,
        segment_no: location.segmentNo,
        segment_uid: location.segmentUid,
        block_index: location.blockIndex ?? null,
      },
      text: payload.text,
      created_at: new Date().toISOString(),
    };
  }

  async function addBookmark(payload: ViewerBookmarkPayload, optimisticLocation?: OptimisticBookmarkLocation) {
    const previousBookmarks = bookmarks.value;
    if (optimisticLocation) {
      const optimisticBookmark = buildOptimisticBookmark(payload, optimisticLocation);
      bookmarks.value = [
        ...bookmarks.value.filter((item) => item.segment_uid !== payload.segment_uid),
        optimisticBookmark,
      ];
    }
    try {
      const response = await addViewerBookmark(options.bookId.value, payload);
      bookmarks.value = response.items;
      void syncListeningState();
      return response.item;
    } catch (error) {
      bookmarks.value = previousBookmarks;
      throw error;
    }
  }

  async function removeBookmark(bookmarkId: string) {
    const previousBookmarks = bookmarks.value;
    bookmarks.value = bookmarks.value.filter((item) => item.id !== bookmarkId);
    try {
      const response = await deleteViewerBookmark(options.bookId.value, bookmarkId);
      bookmarks.value = response.items;
      void syncListeningState();
    } catch (error) {
      bookmarks.value = previousBookmarks;
      throw error;
    }
  }

  watch(
    () => options.bookId.value,
    () => {
      void loadBookmarks();
    },
    { immediate: true },
  );
  watch(syncRevision, () => { void loadBookmarks(); });

  return {
    bookmarks,
    bookmarkedSegmentUids,
    bookmarkError,
    loadingBookmarks,
    addBookmark,
    findBookmarkBySegmentUid,
    loadBookmarks,
    removeBookmark,
  };
}
