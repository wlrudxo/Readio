import { computed, ref, watch, type Ref } from "vue";
import type { TtsSegmentViewItem } from "../components/viewer/ViewerWorkspaceProduction.types";
import { normalizeViewerSegmentNo } from "../lib/readerLocation";

export type ViewerSearchResult = {
  id: string;
  query: string;
  segmentNo: number;
  segmentUid: string;
  chapterTitle: string;
  matchIndex: number;
  previewBefore: string;
  previewMatch: string;
  previewAfter: string;
  percentLabel: string;
};

type UseViewerSearchOptions = {
  segments: Ref<TtsSegmentViewItem[]>;
  resolveSegmentLocation: (segmentUid: string) => { segmentNo: number; path: string } | null;
  resolveChapterTitle: (segmentUid: string) => string;
  resolveDocumentPercent: (segmentUid: string) => string;
  getCurrentSegmentNo?: () => number | null;
  onSelectResult: (result: ViewerSearchResult) => void;
};

function normalizeSearchText(value: string) {
  return value.toLocaleLowerCase();
}

function buildPreview(text: string, matchStart: number, queryLength: number) {
  const contextLength = 26;
  const beforeStart = Math.max(0, matchStart - contextLength);
  const afterEnd = Math.min(text.length, matchStart + queryLength + contextLength);
  return {
    previewBefore: `${beforeStart > 0 ? "..." : ""}${text.slice(beforeStart, matchStart)}`,
    previewMatch: text.slice(matchStart, matchStart + queryLength),
    previewAfter: `${text.slice(matchStart + queryLength, afterEnd)}${afterEnd < text.length ? "..." : ""}`,
  };
}

export function useViewerSearch(options: UseViewerSearchOptions) {
  const query = ref("");
  const submittedQuery = ref("");
  const currentIndex = ref(0);
  const isSearchOpen = ref(false);
  const isSearchPanelOpen = ref(false);

  const results = computed<ViewerSearchResult[]>(() => {
    const rawQuery = submittedQuery.value.trim();
    if (!rawQuery) return [];
    const normalizedQuery = normalizeSearchText(rawQuery);
    const matches: ViewerSearchResult[] = [];

    for (const segment of options.segments.value) {
      if (String(segment.content_kind || "text") !== "text") continue;
      const segmentUid = String(segment.segment_uid || "").trim();
      const location = segmentUid ? options.resolveSegmentLocation(segmentUid) : null;
      const text = String(segment.text || "");
      if (!segmentUid || !location || !text) continue;
      const segmentNo = normalizeViewerSegmentNo(location.segmentNo);
      if (segmentNo === null) continue;

      const normalizedText = normalizeSearchText(text);
      let cursor = 0;
      let matchIndex = 0;
      while (cursor <= normalizedText.length) {
        const matchStart = normalizedText.indexOf(normalizedQuery, cursor);
        if (matchStart < 0) break;
        matchIndex += 1;
        matches.push({
          id: `${segmentUid}:${matchStart}`,
          query: rawQuery,
          segmentNo,
          segmentUid,
          chapterTitle: options.resolveChapterTitle(segmentUid),
          matchIndex,
          ...buildPreview(text, matchStart, rawQuery.length),
          percentLabel: options.resolveDocumentPercent(segmentUid),
        });
        cursor = matchStart + Math.max(1, normalizedQuery.length);
      }
    }

    return matches;
  });

  const currentResult = computed(() => results.value[currentIndex.value] ?? null);
  const hitSegmentNos = computed(() => new Set(results.value.map((result) => result.segmentNo)));
  const currentSegmentNo = computed(() => currentResult.value?.segmentNo ?? null);

  function clampCurrentIndex() {
    if (results.value.length === 0) {
      currentIndex.value = 0;
      return;
    }
    currentIndex.value = Math.min(Math.max(0, currentIndex.value), results.value.length - 1);
  }

  function openSearch() {
    isSearchOpen.value = true;
  }

  function closeSearch() {
    isSearchOpen.value = false;
    isSearchPanelOpen.value = false;
    submittedQuery.value = "";
    currentIndex.value = 0;
  }

  function openSearchPanel() {
    isSearchOpen.value = true;
    isSearchPanelOpen.value = true;
  }

  function closeSearchPanel() {
    isSearchPanelOpen.value = false;
  }

  function selectResult(index: number) {
    if (results.value.length === 0) return;
    currentIndex.value = Math.min(Math.max(0, index), results.value.length - 1);
    const result = currentResult.value;
    if (result) {
      options.onSelectResult(result);
    }
  }

  function goNext() {
    if (results.value.length === 0) return;
    selectResult((currentIndex.value + 1) % results.value.length);
  }

  function goPrevious() {
    if (results.value.length === 0) return;
    selectResult((currentIndex.value - 1 + results.value.length) % results.value.length);
  }

  function resolveInitialResultIndex() {
    const normalizedCurrentSegmentNo = normalizeViewerSegmentNo(options.getCurrentSegmentNo?.() ?? null);
    if (normalizedCurrentSegmentNo === null) return 0;
    const nextIndex = results.value.findIndex((result) => result.segmentNo >= normalizedCurrentSegmentNo);
    return nextIndex >= 0 ? nextIndex : 0;
  }

  function submitSearch() {
    const nextQuery = query.value.trim();
    if (!nextQuery) {
      submittedQuery.value = "";
      currentIndex.value = 0;
      return;
    }
    if (nextQuery === submittedQuery.value.trim()) {
      if (results.value.length === 0) return;
      goNext();
      return;
    }
    submittedQuery.value = nextQuery;
    currentIndex.value = resolveInitialResultIndex();
    if (currentResult.value) {
      options.onSelectResult(currentResult.value);
    }
  }

  watch(results, () => {
    clampCurrentIndex();
  });

  return {
    closeSearch,
    closeSearchPanel,
    currentIndex,
    currentResult,
    currentSegmentNo,
    goNext,
    goPrevious,
    hitSegmentNos,
    isSearchOpen,
    isSearchPanelOpen,
    openSearch,
    openSearchPanel,
    query,
    results,
    selectResult,
    submittedQuery,
    submitSearch,
  };
}
