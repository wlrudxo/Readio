<script setup lang="ts">
import { t } from "../../i18n";
import { BookOpenText, LoaderCircle, PanelLeft, PanelRight } from "lucide-vue-next";
import ViewerScrollSurface from "./ViewerScrollSurface.vue";
import type { TtsSegmentViewItem } from "./ViewerWorkspaceProduction.types";
import type { ReaderDocumentSection, ReaderSegmentNoIndexItem } from "../../types/viewer";
import type { ViewerNavigationTarget } from "../../types/viewerNavigation";
import type { ViewerSettings } from "../../types/viewerSettings";

defineProps<{
  bookId: string;
  errorMessage: string;
  loading: boolean;
  hasContent: boolean;
  viewerSettings: ViewerSettings;
  sections: ReaderDocumentSection[];
  segmentNoIndex: Record<string, ReaderSegmentNoIndexItem>;
  navigationTarget: ViewerNavigationTarget | null;
  activeSegments: TtsSegmentViewItem[];
  selectedSegmentNo: number | null;
  playingSegmentNo: number | null;
  playbackActive: boolean;
  scrappedSegmentNos: Set<number>;
  searchHitSegmentNos: Set<number>;
  currentSearchSegmentNo: number | null;
  ttsStatusEnabled: boolean;
  segmentStatusEnabled: boolean;
  hideVisualAssets: boolean;
  leftSidebarOpen: boolean;
  rightSidebarOpen: boolean;
  shellBackground: string;
  shellFontFamily: string;
}>();

const emit = defineEmits<{
  "open-left": [];
  "open-right": [];
  "visible-segment": [segmentNo: number | null, segmentUid: string | null, path: string];
  "segment-selected": [segmentNo: number | null];
  "segment-context-menu": [payload: {
    segmentNo: number;
    segmentUid: string | null;
    text: string;
    x: number;
    y: number;
  }];
}>();
</script>

<template>
  <main
    class="viewer-document relative min-h-0 flex-1 overflow-hidden"
    :class="{ 'viewer-hide-visual-assets': hideVisualAssets }"
    :style="{ backgroundColor: shellBackground, fontFamily: shellFontFamily }"
  >
    <button
      v-if="!leftSidebarOpen && !errorMessage && !loading && hasContent && sections.length > 0"
      type="button"
      class="absolute left-3 top-3 z-30 flex h-9 w-9 items-center justify-center rounded-full border border-border/60 bg-card/90 text-muted-foreground shadow-sm backdrop-blur transition-colors hover:bg-card hover:text-foreground"
      :title="t('documentPane.openContents')"
      @click="emit('open-left')"
    >
      <PanelLeft :size="16" />
    </button>

    <button
      v-if="!rightSidebarOpen && !errorMessage && !loading && hasContent && sections.length > 0"
      type="button"
      class="absolute right-3 top-3 z-30 flex h-9 w-9 items-center justify-center rounded-full border border-border/60 bg-card/90 text-muted-foreground shadow-sm backdrop-blur transition-colors hover:bg-card hover:text-foreground"
      :title="t('documentPane.openReaderPanel')"
      @click="emit('open-right')"
    >
      <PanelRight :size="16" />
    </button>

    <div
      v-if="errorMessage"
      class="flex h-full items-center justify-center px-6 text-center text-sm text-destructive"
    >
      {{ errorMessage }}
    </div>

    <div
      v-else-if="loading"
      class="flex h-full flex-col items-center justify-center gap-3 px-6 text-center"
    >
      <LoaderCircle class="animate-spin text-faint-foreground" :size="28" />
      <p class="text-sm text-faint-foreground">{{ t("documentPane.loading") }}</p>
    </div>

    <div
      v-else-if="!hasContent || sections.length === 0"
      class="flex h-full flex-col items-center justify-center gap-3 px-6 text-center"
    >
      <BookOpenText :size="40" class="text-faint-foreground" />
      <p class="text-sm text-faint-foreground">{{ t("documentPane.selectAnEPUBInTheLibrary") }}</p>
    </div>

    <ViewerScrollSurface
      v-else
      :book-id="bookId"
      :viewer-settings="viewerSettings"
      :sections="sections"
      :segment-no-index="segmentNoIndex"
      :navigation-target="navigationTarget"
      :active-segments="activeSegments"
      :selected-segment-no="selectedSegmentNo"
      :playing-segment-no="playingSegmentNo"
      :playback-active="playbackActive"
      :scrapped-segment-nos="scrappedSegmentNos"
      :search-hit-segment-nos="searchHitSegmentNos"
      :current-search-segment-no="currentSearchSegmentNo"
      :tts-status-enabled="ttsStatusEnabled"
      :segment-status-enabled="segmentStatusEnabled"
      @visible-segment="(segmentNo, segmentUid, path) => emit('visible-segment', segmentNo, segmentUid, path)"
      @segment-selected="emit('segment-selected', $event)"
      @segment-context-menu="emit('segment-context-menu', $event)"
    />

  </main>
</template>

<style scoped>
.viewer-document :deep(.viewer-merged-body img.reader-gaiji-inline) {
  display: inline-block;
  width: 1.15em !important;
  height: 1.15em !important;
  max-width: 1.15em !important;
  max-height: 1.15em !important;
  margin: 0 0.12em;
  object-fit: contain;
  writing-mode: horizontal-tb !important;
  text-orientation: mixed !important;
  vertical-align: -0.18em;
}

.viewer-document :deep(.viewer-merged-body img.reader-gaiji-inline.reader-gaiji-line) {
  width: 1.15em !important;
  height: 0.92em !important;
  max-width: 1.15em !important;
  max-height: 0.92em !important;
  margin: 0 0.04em;
  transform: rotate(-90deg);
  transform-origin: 50% 50%;
  vertical-align: -0.08em;
}

.viewer-document :deep(.viewer-merged-body img.reader-gaiji-inline.reader-gaiji-wide) {
  width: 1.45em !important;
  max-width: 1.45em !important;
}

.viewer-document :deep(.viewer-merged-body img.reader-gaiji-inline.reader-gaiji-arrow) {
  transform: rotate(-90deg);
  transform-origin: 50% 50%;
}

.viewer-document :deep(.viewer-merged-body img.reader-gaiji-block) {
  display: inline-block;
  width: 3.2em !important;
  height: 3.2em !important;
  max-width: 3.2em !important;
  max-height: 3.2em !important;
  object-fit: contain;
}

.viewer-document :deep(.reader-segment-fragment.reader-segment-scrapped) {
  box-shadow: none;
  text-decoration-line: underline !important;
  text-decoration-style: solid !important;
  text-decoration-color: var(--color-primary) !important;
  text-decoration-thickness: 2px !important;
  text-underline-offset: 0.18em;
}

.viewer-hide-visual-assets :deep(.viewer-merged-body img),
.viewer-hide-visual-assets :deep(.viewer-merged-body svg),
.viewer-hide-visual-assets :deep(.viewer-merged-body image),
.viewer-hide-visual-assets :deep(.viewer-merged-body video),
.viewer-hide-visual-assets :deep(.viewer-merged-body canvas),
.viewer-hide-visual-assets :deep(.viewer-merged-body iframe),
.viewer-hide-visual-assets :deep(.viewer-merged-body embed),
.viewer-hide-visual-assets :deep(.viewer-merged-body object),
.viewer-hide-visual-assets :deep(.viewer-merged-body figure) {
  display: none !important;
}
</style>
