<script setup lang="ts">
import { t } from "../i18n";
import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import ViewerDocumentPane from "../components/viewer/ViewerDocumentPane.vue";
import ViewerSearchBar from "../components/viewer/ViewerSearchBar.vue";
import ViewerSegmentContextMenu from "../components/viewer/ViewerSegmentContextMenu.vue";
import ViewerTitleBar from "../components/viewer/ViewerTitleBar.vue";
import ViewerTocSidebar from "../components/viewer/ViewerTocSidebar.vue";
import ViewerWorkspaceSidebar from "../components/viewer/ViewerWorkspaceSidebar.vue";
import { useViewerDocument } from "../composables/useViewerDocument";
import { useViewerMarks } from "../composables/useViewerMarks";
import { useViewerProgressLabels } from "../composables/useViewerProgressLabels";
import { useViewerReaderState } from "../composables/useViewerReaderState";
import { useViewerSearchController } from "../composables/useViewerSearchController";
import { useViewerSegmentContextMenu } from "../composables/useViewerSegmentContextMenu";
import { useViewerSpeakerLabelCommand } from "../composables/useViewerSpeakerLabelCommand";
import { useAppSettingsStore } from "../store/appSettingsStore";
import { useToastStore } from "../store/toastStore";
import { usePlaybackStore } from "../store/playbackStore";
import { useViewerProgressStore } from "../store/viewerProgressStore";
import { useViewerSettingsStore } from "../store/viewerSettingsStore";
import { useViewerSegments } from "../composables/useViewerSegments";
import {
  createReaderSegmentLocationIndex,
  getOrderedReaderPaths,
  normalizeViewerSegmentNo,
  readerBoundaryHasSegments,
  resolveReaderPathForSegmentNo,
  resolveReaderSegmentLocationByUid,
} from "../lib/readerLocation";
import { createViewerPositionLogger } from "../lib/viewerPositionDiagnostics";
import { apiUrl } from "../lib/api";

const route = useRoute();
const appSettingsStore = useAppSettingsStore();
const toastStore = useToastStore();
const playbackStore = usePlaybackStore();
const viewerSettingsStore = useViewerSettingsStore();
const viewerProgressStore = useViewerProgressStore();

const leftSidebarOpen = ref(true);
const rightSidebarOpen = ref(window.innerWidth >= 1400);
const playingSegmentNo = ref<number | null>(null);
const playbackAudioRevision = ref(0);
const visibleSegmentNo = ref<number | null>(null);
const visibleReaderPath = ref("");
const restoredSelectionBookId = ref("");

const bookId = computed(() =>
  typeof route.params.bookId === "string" ? route.params.bookId : "",
);
const viewerBookCoverUrl = computed(() =>
  book.value?.metadata?.cover_image && bookId.value
    ? apiUrl(`/books/${encodeURIComponent(bookId.value)}/cover`)
    : null,
);
const viewerDisplayTitle = computed(() =>
  book.value?.metadata?.title
  ?? book.value?.metadata?.metadata_lookup?.selected?.title
  ?? book.value?.title
  ?? t("viewer.reader"),
);
const positionLog = createViewerPositionLogger(() => ({
  bookId: bookId.value,
}));
const ttsStatusEnabled = computed({
  get: () => viewerSettingsStore.viewerSettings.ttsSegmentsEnabled,
  set: (value: boolean) => {
    viewerSettingsStore.updateViewerSettings({ ttsSegmentsEnabled: value });
  },
});
const segmentStatusEnabled = computed({
  get: () => canProduce.value && viewerSettingsStore.viewerSettings.segmentStatusEnabled,
  set: (value: boolean) => {
    viewerSettingsStore.updateViewerSettings({ segmentStatusEnabled: value });
  },
});
const viewerSettingsErrors = computed(() =>
  [
    viewerSettingsStore.viewerSettingsLoadError,
    viewerSettingsStore.viewerSettingsPersistError,
  ].filter(Boolean),
);

const readerDocumentEnabled = computed(() => Boolean(bookId.value));
const { book, documentPayload, documentError, loadingDocument, invalidateDocumentCache } = useViewerDocument({
  bookId,
  enabled: readerDocumentEnabled,
});
const canProduce = computed(() => book.value?.can_produce === true);
watch(documentError, (error) => { if (error && canProduce.value) rightSidebarOpen.value = true; });

const segmentNoIndex = computed(() => documentPayload.value?.segment_no_index ?? {});
const segmentLocationIndex = computed(() =>
  createReaderSegmentLocationIndex(documentPayload.value),
);

function resolveSegmentLocationByUid(segmentUid: string | null | undefined) {
  return resolveReaderSegmentLocationByUid(segmentUid, segmentLocationIndex.value);
}

const {
  focusLocation,
  pendingNavigationTarget,
  persistReadingProgress,
  readingRestoreError,
  acceptCurrentReadingPosition,
  readerShellBackground,
  readerShellFontFamily,
  selectChapter,
  sidebarChapters,
  viewer,
} = useViewerReaderState({
  bookId,
  viewerSettings: computed(() => viewerSettingsStore.viewerSettings),
  viewerProgressStore,
  resolveSegmentLocationByUid,
  viewerPayloadOverride: computed(() => documentPayload.value),
});

const {
  activeReaderSegments,
  audioSummary,
  chapterRanges,
  statusIndexError,
  generatingBatchTts,
  generatingSelectedTtsSegment,
  generateTtsRange,
  lastTtsJobManifest,
  loadingSelectedSegmentDetail,
  loadingStatusIndex,
  loadingTtsJobManifest,
  selectedSegmentNo,
  selectedTtsSegment,
  documentV2Busy,
  statusIndexSegments,
  bootstrapDocumentV2Project,
  generateSelectedTtsSegment,
  resolveSegment,
  loadStatusIndexSegments,
  refreshStatusIndexAndSelectedDetail,
} = useViewerSegments({
  bookId,
  ttsStatusEnabled,
  segmentStatusEnabled,
  ttsSettings: computed(() => appSettingsStore.appSettings.tts),
  onSegmentsChanged: () => {},
  onSelectionChanged: () => {},
  onGenerated: () => {
    playbackAudioRevision.value += 1;
  },
  onDocumentV2Bootstrapped: async () => {
    await invalidateDocumentCache();
  },
});
// Only the synthetic lead-in has an app-provided title. Keep authored chapter names verbatim.
const displayedRanges = computed(() => {
  const lead = sidebarChapters.value.find(chapter => chapter.source === "unlisted_body");
  if (!lead?.chapter_uid) return chapterRanges.value;
  return chapterRanges.value.map(range => range.chapter_uid === lead.chapter_uid
    ? { ...range, chapter_title: lead.title } : range);
});

const { savingSpeakerLabel: savingContextSpeaker, applySpeakerLabel } = useViewerSpeakerLabelCommand({
  bookId,
  toastStore,
  onApplied: async (segmentNo) => {
    setSelectedSegmentNo(segmentNo);
    await refreshStatusIndexAndSelectedSegment(segmentNo);
  },
});

async function refreshViewerAfterMetadataRegenerated() {
  await invalidateDocumentCache();
}

const {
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
  removeBookmark,
  updateScrap,
  removeScrapFromList,
} = useViewerMarks({
  bookId,
  segmentLocationIndex,
  findSegmentText,
  playback: playbackStore,
  toastStore,
  positionLog,
  setSelectedSegmentNo,
  focusLocation,
});

async function refreshSegmentStatusAfterCharacterCastSave() {
  await refreshStatusIndexAndSelectedSegment();
}

async function refreshSegmentStatusAfterTtsRulesSave() {
  await refreshStatusIndexAndSelectedSegment();
}

async function refreshStatusIndexAndSelectedSegment(segmentNo = selectedSegmentNo.value) {
  await refreshStatusIndexAndSelectedDetail(segmentNo);
}
const spineBoundaries = computed(() => viewer.value?.spine_boundaries ?? {});

const mergedReaderError = documentError;
const mergedReaderLoading = loadingDocument;

const orderedSpinePaths = computed(() =>
  getOrderedReaderPaths(documentPayload.value?.sections ?? []),
);

const segmentLocationByNo = computed(() => segmentLocationIndex.value.byNo);

function normalizeSegmentNo(value: number | null | undefined) {
  return normalizeViewerSegmentNo(value);
}

function resolvePathForSegmentNo(segmentNo: number | null) {
  return resolveReaderPathForSegmentNo(segmentNo, segmentNoIndex.value);
}

function isSegmentlessReaderPath(path: string | null | undefined) {
  const normalizedPath = String(path || "").trim();
  if (!normalizedPath) return false;
  return !readerBoundaryHasSegments(spineBoundaries.value[normalizedPath]);
}

const effectiveCurrentSegmentNo = computed(() => {
  return (
    normalizeSegmentNo(visibleSegmentNo.value) ??
    normalizeSegmentNo(pendingNavigationTarget.value?.segmentNo ?? null)
  );
});

const playbackPositionSegmentNo = computed(() => (
  normalizeSegmentNo(playingSegmentNo.value) ??
  normalizeSegmentNo(selectedSegmentNo.value) ??
  normalizeSegmentNo(visibleSegmentNo.value)
));

const playbackPosition = computed(() => {
  const segmentNo = playbackPositionSegmentNo.value;
  if (segmentNo === null) {
    return {
      segmentNo: null,
      chapterTitle: effectiveSelectedChapter.value?.title || viewerDisplayTitle.value || t("packageExport.text"),
      chapterPercentLabel: "-",
      documentPercentLabel: "-",
    };
  }
  return {
    segmentNo,
    chapterTitle: resolveChapterTitleBySegmentNo(segmentNo),
    chapterPercentLabel: resolveChapterPercentLabelBySegmentNo(segmentNo),
    documentPercentLabel: resolveDocumentPercentBySegmentNo(segmentNo),
  };
});

const effectiveCurrentPath = computed(() => {
  return resolvePathForSegmentNo(effectiveCurrentSegmentNo.value) || visibleReaderPath.value;
});

const {
  effectiveSelectedChapter,
  resolveChapterPercentLabelBySegmentNo,
  resolveChapterTitleBySegmentNo,
  resolveDocumentPercentBySegmentNo,
  tocChapterProgress,
} = useViewerProgressLabels({
  viewer,
  documentPayload,
  sidebarChapters,
  orderedSpinePaths,
  spineBoundaries,
  currentSegmentNo: effectiveCurrentSegmentNo,
  currentPath: visibleReaderPath,
  chapterPathBySectionPath: computed(() =>
    Object.fromEntries(
      (documentPayload.value?.sections ?? []).map((section) => [
        section.path,
        section.chapter_path || section.path,
      ]),
    ),
  ),
});

function navigateToSearchSegment(location: { path: string; segmentNo: number; segmentUid: string }) {
  focusLocation({
    path: location.path,
    segmentNo: location.segmentNo,
    segmentUid: location.segmentUid,
    preserveProgress: false,
    source: "search",
  });
}

const {
  closeSearch,
  closeSearchPanel,
  currentIndex: currentSearchIndex,
  goNext: goNextSearchResult,
  goPrevious: goPreviousSearchResult,
  isSearchOpen,
  isSearchPanelOpen,
  openViewerSearchPanel,
  query: searchQuery,
  results: searchResults,
  selectResult: selectSearchResult,
  submittedQuery: submittedSearchQuery,
  submitSearch,
  activeSearchHitSegmentNos,
  activeCurrentSearchSegmentNo,
  focusRequest: searchFocusRequest,
  readerDecorationSegments,
} = useViewerSearchController({
  bookId,
  segments: statusIndexSegments,
  activeReaderSegments,
  loadingSegments: loadingStatusIndex,
  rightSidebarOpen,
  loadSegments: loadStatusIndexSegments,
  resolveSegmentLocationByUid,
  resolveChapterTitleBySegmentNo,
  resolveDocumentPercentBySegmentNo,
  getCurrentSegmentNo: () => effectiveCurrentSegmentNo.value,
  navigateToSegment: navigateToSearchSegment,
  onUnresolvedResult: (result) => {
    positionLog.error("search-result-uid-unresolved", {
      segmentNo: result.segmentNo,
      segmentUid: result.segmentUid,
    });
  },
});

function handleSegmentSelection(segmentNo: number | null) {
  segmentContextMenu.value = null;
  if (segmentNo === null) {
    setSelectedSegmentNo(null);
    return;
  }
  focusSegment(segmentNo);
}

function setSelectedSegmentNo(segmentNo: number | null) {
  selectedSegmentNo.value = segmentNo;
}

function findSegmentText(segmentNo: number) {
  const normalizedSegmentNo = normalizeSegmentNo(segmentNo);
  if (normalizedSegmentNo === null) return "";
  const segment =
    statusIndexSegments.value.find((item) => normalizeSegmentNo(item.segment_no) === normalizedSegmentNo) ??
    readerDecorationSegments.value.find((item) => normalizeSegmentNo(item.segment_no) === normalizedSegmentNo);
  return String(segment?.text || "").trim();
}

const {
  canPlayContextSegment,
  closeSegmentContextMenu,
  contextPlayButtonTitle,
  contextSpeakerKey,
  contextSpeakerOptions,
  copyContextSegmentText,
  applyContextSpeakerLabel,
  contextScrap,
  loadingContextSpeakers,
  openSegmentContextMenu,
  playContextSegment,
  regenerateContextSegment,
  segmentContextMenu,
  segmentContextMenuRef,
  scrapContextSegment,
  unscrapContextSegment,
} = useViewerSegmentContextMenu({
  canProduce,
  bookId,
  selectedTtsSegment,
  segmentLocationByNo,
  savingSpeakerLabel: savingContextSpeaker,
  generatingSelectedTtsSegment,
  toastStore,
  playbackStore,
  applySpeakerLabel,
  findScrapBySegmentUid,
  saveScrap,
  removeScrap,
  findSegmentText,
  generateSelectedTtsSegment,
  resolveSegment,
  resolveSegmentLocationByUid,
  selectSegment: focusSegment,
  setSelectedSegmentNo,
});

function handlePlayingSegmentUpdate(segmentNo: number | null) {
  playingSegmentNo.value = segmentNo;
  persistSegmentProgress(segmentNo);
}

function persistSegmentProgress(segmentNo: number | null) {
  const normalizedSegmentNo = normalizeSegmentNo(segmentNo);
  if (normalizedSegmentNo === null) return false;
  const segmentLocation = segmentLocationByNo.value.get(normalizedSegmentNo);
  if (!segmentLocation) {
    return false;
  }
  persistReadingProgress(segmentLocation.path, segmentLocation.segmentNo, segmentLocation.segmentUid);
  return true;
}

function handleVisibleSegmentUpdate(segmentNo: number | null, segmentUid: string | null = null, path = "") {
  const normalizedPath = String(path || "").trim();
  if (normalizedPath && orderedSpinePaths.value.includes(normalizedPath)) {
    visibleReaderPath.value = normalizedPath;
  }
  visibleSegmentNo.value = segmentNo;
  if (playingSegmentNo.value !== null) {
    return;
  }
  if (segmentNo === null) {
    if (isSegmentlessReaderPath(normalizedPath)) persistReadingProgress(normalizedPath, null, null);
    return;
  }
  const normalizedSegmentUid = String(segmentUid || "").trim();
  if (!normalizedSegmentUid) {
    positionLog.error("visible-segment-uid-missing", {
      segmentNo,
    });
    return;
  }
  const segmentLocation = resolveSegmentLocationByUid(normalizedSegmentUid);
  if (!segmentLocation) {
    positionLog.error("visible-segment-uid-unresolved", {
      segmentNo,
      segmentUid: normalizedSegmentUid,
    });
    return;
  }
  persistReadingProgress(segmentLocation.path, segmentLocation.segmentNo, normalizedSegmentUid);
}

function focusSegment(segmentNo: number) {
  const normalizedSegmentNo = normalizeSegmentNo(segmentNo);
  if (normalizedSegmentNo === null) {
    return;
  }
  const segmentLocation = segmentLocationByNo.value.get(normalizedSegmentNo);
  if (!segmentLocation) {
    setSelectedSegmentNo(segmentNo);
    positionLog.error("selection-segment-location-missing", {
      segmentNo: normalizedSegmentNo,
    });
    return;
  }
  setSelectedSegmentNo(segmentLocation.segmentNo);
  persistSegmentProgress(segmentLocation.segmentNo);
  if (segmentLocation.path === effectiveCurrentPath.value) {
    return;
  }
  focusLocation({
    path: segmentLocation.path,
    segmentNo: segmentLocation.segmentNo,
    segmentUid: segmentLocation.segmentUid,
    preserveProgress: false,
    source: "selection",
  });
}

watch(
  () => bookId.value,
  () => {
    restoredSelectionBookId.value = "";
  },
);

watch(
  () => pendingNavigationTarget.value,
  (target) => {
    if (
      !target ||
      target.source !== "restore" ||
      restoredSelectionBookId.value === bookId.value
    ) {
      return;
    }
    const restoredSegmentNo = normalizeSegmentNo(target.segmentNo);
    if (restoredSegmentNo === null) return;
    setSelectedSegmentNo(restoredSegmentNo);
    restoredSelectionBookId.value = bookId.value;
  },
  { immediate: true },
);

</script>

<template>
  <div
    class="relative flex h-screen flex-col bg-muted text-foreground"
    @click="closeSegmentContextMenu"
  >
    <ViewerTitleBar
      :can-produce="canProduce"
      :title="viewerDisplayTitle"
      :author="viewer?.book.metadata?.author"
      :left-sidebar-open="leftSidebarOpen"
      :right-sidebar-open="rightSidebarOpen"
      @toggle-left="leftSidebarOpen = !leftSidebarOpen"
      @toggle-right="rightSidebarOpen = !rightSidebarOpen"
    />

    <div v-if="readingRestoreError" class="flex items-center justify-center gap-4 bg-warning-soft px-4 py-2 text-xs text-warning">
      {{ readingRestoreError }}
      <button class="underline" @click="acceptCurrentReadingPosition">{{ t("viewer.recordFromHere") }}</button>
    </div>
    <ViewerSearchBar
      :open="isSearchOpen"
      :query="searchQuery"
      :current-index="currentSearchIndex"
      :total="searchResults.length"
      :focus-request="searchFocusRequest"
      @update-query="searchQuery = $event"
      @search="submitSearch"
      @previous="goPreviousSearchResult"
      @next="goNextSearchResult"
      @open-panel="openViewerSearchPanel"
      @close="closeSearch"
    />

    <div class="flex min-h-0 flex-1 overflow-hidden">
      <ViewerTocSidebar
        :book-id="bookId"
        :book-title="viewerDisplayTitle"
        :book-author="viewer?.book.metadata?.author"
        :book-cover-url="viewerBookCoverUrl"
        :viewer-font-family="readerShellFontFamily"
        :open="leftSidebarOpen"
        :loading="mergedReaderLoading"
        :has-error="Boolean(mergedReaderError)"
        :chapters="sidebarChapters"
        :show-chapter-titles="viewerSettingsStore.viewerSettings.showTocChapterTitles"
        :bookmarks="bookmarks"
        :bookmarked-segment-nos="bookmarkedSegmentNos"
        :loading-bookmarks="loadingBookmarks"
        :scraps="scraps"
        :loading-scraps="loadingScraps"
        :selected-chapter-path="effectiveSelectedChapter?.path ?? ''"
        :chapter-progress-labels="tocChapterProgress"
        :playback-audio-revision="playbackAudioRevision"
        :playback-position="playbackPosition"
        :selected-tts-segment="selectedTtsSegment"
        :tts-segments="statusIndexSegments"
        @close="leftSidebarOpen = false"
        @toggle-chapter-titles="viewerSettingsStore.updateViewerSettings({ showTocChapterTitles: !viewerSettingsStore.viewerSettings.showTocChapterTitles })"
        @select="selectChapter"
        @select-bookmark="selectMark"
        @remove-bookmark="removeBookmark"
        @select-scrap="selectMark"
        @update-scrap="updateScrap"
        @remove-scrap="removeScrapFromList"
        @select-tts-segment="handleSegmentSelection"
        @update-playing-segment="handlePlayingSegmentUpdate"
        @toggle-bookmark="toggleBookmarkForSegment"
      />

      <ViewerDocumentPane
        :book-id="bookId"
        :error-message="mergedReaderError"
        :loading="mergedReaderLoading"
        :has-content="Boolean(documentPayload?.sections.length)"
        :viewer-settings="viewerSettingsStore.viewerSettings"
        :sections="documentPayload?.sections ?? []"
        :segment-no-index="segmentNoIndex"
        :navigation-target="pendingNavigationTarget"
        :active-segments="readerDecorationSegments"
        :selected-segment-no="selectedSegmentNo"
        :playing-segment-no="playingSegmentNo"
        :playback-active="playbackStore.effectiveIsPlaying"
        :scrapped-segment-nos="scrappedSegmentNos"
        :search-hit-segment-nos="activeSearchHitSegmentNos"
        :current-search-segment-no="activeCurrentSearchSegmentNo"
        :tts-status-enabled="ttsStatusEnabled"
        :segment-status-enabled="segmentStatusEnabled"
        :hide-visual-assets="appSettingsStore.appSettings.hideVisualAssets"
        :left-sidebar-open="leftSidebarOpen"
        :right-sidebar-open="rightSidebarOpen"
        :shell-background="readerShellBackground"
        :shell-font-family="readerShellFontFamily"
        @open-left="leftSidebarOpen = true"
        @open-right="rightSidebarOpen = true"
        @visible-segment="handleVisibleSegmentUpdate"
        @segment-selected="handleSegmentSelection"
        @segment-context-menu="openSegmentContextMenu"
      />

      <ViewerWorkspaceSidebar
        :book-id="bookId"
        :book="book"
        :document-error="documentError"
        :open="rightSidebarOpen"
        :settings="viewerSettingsStore.viewerSettings"
        :settings-errors="viewerSettingsErrors"
        :loading-tts-segment="loadingStatusIndex || loadingSelectedSegmentDetail"
        :selected-tts-segment="selectedTtsSegment"
        :tts-segments="statusIndexSegments"
        :chapter-ranges="displayedRanges"
        :audio-summary="audioSummary"
        :loading-status-index="loadingStatusIndex"
        :status-index-error="statusIndexError"
        :has-tts-segments="activeReaderSegments.length > 0"
        :tts-status-enabled="ttsStatusEnabled"
        :generating-batch-tts="generatingBatchTts"
        :loading-tts-job-manifest="loadingTtsJobManifest"
        :tts-job-manifest="lastTtsJobManifest"
        :document-v2-busy="documentV2Busy"
        :search-mode="isSearchPanelOpen"
        :search-query="submittedSearchQuery"
        :search-results="searchResults"
        :current-search-index="currentSearchIndex"
        @close="rightSidebarOpen = false"
        @update-settings="viewerSettingsStore.updateViewerSettings"
        @reset-settings="viewerSettingsStore.resetViewerSettings"
        @select-tts-segment="handleSegmentSelection"
        @generate-tts-range="generateTtsRange"
        @bootstrap-document-v2="bootstrapDocumentV2Project"
        @metadata-regenerated="refreshViewerAfterMetadataRegenerated"
        @character-cast-saved="refreshSegmentStatusAfterCharacterCastSave"
        @tts-rules-saved="refreshSegmentStatusAfterTtsRulesSave"
        @reload-status-index="loadStatusIndexSegments()"
        @close-search-panel="closeSearchPanel"
        @select-search-result="selectSearchResult"
      />
    </div>

    <ViewerSegmentContextMenu
      v-if="segmentContextMenu"
      ref="segmentContextMenuRef"
      :menu="segmentContextMenu"
      :can-produce="canProduce"
      :can-play="canPlayContextSegment"
      :play-button-title="contextPlayButtonTitle"
      :scrap-category="contextScrap()?.category ?? null"
      :generating-segment="generatingSelectedTtsSegment"
      :loading-speakers="loadingContextSpeakers"
      :saving-speaker="savingContextSpeaker"
      :speaker-key="contextSpeakerKey"
      :speaker-options="contextSpeakerOptions"
      @play="playContextSegment"
      @scrap="scrapContextSegment"
      @unscrap="unscrapContextSegment"
      @copy="copyContextSegmentText"
      @regenerate="regenerateContextSegment"
      @apply-speaker="applyContextSpeakerLabel"
    />
  </div>
</template>
