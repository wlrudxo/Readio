import { t } from "../i18n";
import { computed, onBeforeUnmount, onMounted, ref, type Ref } from "vue";
import type { TtsSegmentViewItem } from "../components/viewer/ViewerWorkspaceProduction.types";
import { useViewerSearch, type ViewerSearchResult } from "./useViewerSearch";

type SegmentLocation = {
  path: string;
  segmentNo: number;
};

type UseViewerSearchControllerOptions = {
  bookId: Ref<string>;
  segments: Ref<TtsSegmentViewItem[]>;
  activeReaderSegments: Ref<TtsSegmentViewItem[]>;
  loadingSegments: Ref<boolean>;
  rightSidebarOpen: Ref<boolean>;
  loadSegments: () => void;
  resolveSegmentLocationByUid: (segmentUid: string) => SegmentLocation | null;
  resolveChapterTitleBySegmentNo: (segmentNo: number) => string;
  resolveDocumentPercentBySegmentNo: (segmentNo: number) => string;
  getCurrentSegmentNo?: () => number | null;
  navigateToSegment: (location: SegmentLocation & { segmentUid: string }) => void;
  onUnresolvedResult?: (result: ViewerSearchResult) => void;
};

function isEditableKeyboardTarget(target: EventTarget | null) {
  if (!(target instanceof HTMLElement)) return false;
  const tagName = target.tagName.toLowerCase();
  return (
    target.isContentEditable ||
    tagName === "input" ||
    tagName === "textarea" ||
    tagName === "select"
  );
}

export function useViewerSearchController(options: UseViewerSearchControllerOptions) {
  const focusRequest = ref(0);

  function resolveSearchChapterTitle(segmentUid: string) {
    const segmentLocation = options.resolveSegmentLocationByUid(segmentUid);
    return segmentLocation
      ? options.resolveChapterTitleBySegmentNo(segmentLocation.segmentNo)
      : t("packageExport.text");
  }

  function resolveSearchDocumentPercent(segmentUid: string) {
    const segmentLocation = options.resolveSegmentLocationByUid(segmentUid);
    return segmentLocation
      ? options.resolveDocumentPercentBySegmentNo(segmentLocation.segmentNo)
      : "-";
  }

  function handleSearchResultSelected(result: ViewerSearchResult) {
    const segmentLocation = options.resolveSegmentLocationByUid(result.segmentUid);
    if (!segmentLocation) {
      options.onUnresolvedResult?.(result);
      return;
    }
    options.navigateToSegment({
      ...segmentLocation,
      segmentUid: result.segmentUid,
    });
  }

  const search = useViewerSearch({
    segments: options.segments,
    resolveSegmentLocation: options.resolveSegmentLocationByUid,
    resolveChapterTitle: resolveSearchChapterTitle,
    resolveDocumentPercent: resolveSearchDocumentPercent,
    getCurrentSegmentNo: options.getCurrentSegmentNo,
    onSelectResult: handleSearchResultSelected,
  });

  const isSearchActive = computed(() => search.isSearchOpen.value || search.isSearchPanelOpen.value);
  const activeSearchHitSegmentNos = computed(() => (
    isSearchActive.value ? search.hitSegmentNos.value : new Set<number>()
  ));
  const activeCurrentSearchSegmentNo = computed(() => (
    isSearchActive.value ? search.currentSegmentNo.value : null
  ));
  const readerDecorationSegments = computed(() =>
    isSearchActive.value
      ? options.segments.value
      : options.activeReaderSegments.value,
  );

  function ensureSearchSegmentsLoaded() {
    if (options.bookId.value && options.segments.value.length === 0 && !options.loadingSegments.value) {
      options.loadSegments();
    }
  }

  function openViewerSearch() {
    ensureSearchSegmentsLoaded();
    search.openSearch();
    focusRequest.value += 1;
  }

  function openViewerSearchPanel() {
    ensureSearchSegmentsLoaded();
    options.rightSidebarOpen.value = true;
    search.openSearchPanel();
  }

  function handleGlobalKeydown(event: KeyboardEvent) {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") {
      event.preventDefault();
      openViewerSearch();
      return;
    }
    if (event.key === "Escape" && search.isSearchOpen.value && !isEditableKeyboardTarget(event.target)) {
      search.closeSearch();
    }
  }

  onMounted(() => {
    window.addEventListener("keydown", handleGlobalKeydown);
  });

  onBeforeUnmount(() => {
    window.removeEventListener("keydown", handleGlobalKeydown);
  });

  return {
    ...search,
    activeCurrentSearchSegmentNo,
    activeSearchHitSegmentNos,
    focusRequest,
    openViewerSearchPanel,
    readerDecorationSegments,
  };
}
