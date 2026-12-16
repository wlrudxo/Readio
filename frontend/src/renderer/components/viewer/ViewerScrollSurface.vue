<script setup lang="ts">
import { t } from "../../i18n";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { TtsSegmentViewItem } from "./ViewerWorkspaceProduction.types";
import type { ReaderDocumentSection, ReaderSegmentNoIndexItem } from "../../types/viewer";
import type { ViewerNavigationSource, ViewerNavigationTarget } from "../../types/viewerNavigation";
import { useDomSegmentDecoration } from "../../composables/useDomSegmentDecoration";
import { rewriteReaderSectionHtml } from "../../composables/useReaderSectionHtml";
import { buildReaderSegmentSelector, readReaderElementSegmentNo, readReaderElementSegmentUid } from "../../lib/readerDomDataset";
import { normalizeViewerSegmentNo, resolveReaderPathForSegmentNo } from "../../lib/readerLocation";
import { shouldIgnoreReaderKeyboardNavigation } from "../../lib/readerKeyboardNavigation";
import { createViewerPositionLogger } from "../../lib/viewerPositionDiagnostics";
import { viewerFontFamilyCssMap, viewerThemeSurfaceMap, type ViewerSettings } from "../../types/viewerSettings";

const props = defineProps<{
  bookId: string;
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
}>();

const emit = defineEmits<{
  "visible-segment": [segmentNo: number | null, segmentUid: string | null, path: string];
  "segment-selected": [segmentNo: number | null];
  "segment-context-menu": [payload: { segmentNo: number; segmentUid: string | null; text: string; x: number; y: number }];
}>();

// Sections render as a sliding window around the reading position; scrolling extends it.
const MAX_RENDERED_SECTIONS = 5;
// Playback keeps the current sentence on this line of the viewport, as Readio does.
const FOLLOW_LINE = 0.4;
const TOP_MARGIN_PX = 24;
// The reading position is read just below the margin a navigation leaves above its target.
const READING_LINE_PX = TOP_MARGIN_PX + 8;
const SEGMENT_ANCHOR_SELECTOR = "[data-reader-segment-no]";

// "section" puts a section start flush with the top; its own padding separates it from the previous one.
type Placement = "top" | "reveal" | "follow" | "section";

const scrollRef = ref<HTMLElement | null>(null);
const windowStart = ref(0);
const windowEnd = ref(-1);
const followSuspended = ref(false);
let navigating = false;
let visibleFrame = 0;
const renderedHtmlCache = new WeakMap<ReaderDocumentSection, string>();

const positionLog = createViewerPositionLogger(() => ({
  bookId: props.bookId,
  windowStart: windowStart.value,
  windowEnd: windowEnd.value,
}));

const renderedSections = computed(() => props.sections.slice(windowStart.value, windowEnd.value + 1).map((section) => {
  let html = renderedHtmlCache.get(section);
  if (html === undefined) {
    html = rewriteReaderSectionHtml(props.bookId, section);
    renderedHtmlCache.set(section, html);
  }
  return { path: section.path, renderedHtml: html };
}));

const columnStyle = computed(() => {
  const settings = props.viewerSettings;
  return {
    width: `min(calc(100% - 1.5rem), ${settings.contentMaxWidth}px)`,
    backgroundColor: viewerThemeSurfaceMap[settings.theme].panel,
    "--viewer-body-font-family": viewerFontFamilyCssMap[settings.fontFamily],
    "--viewer-body-font-size": `${16 * (settings.fontScale / 100)}px`,
    "--viewer-body-line-height": String(settings.lineHeight),
    "--viewer-paragraph-spacing": `${settings.paragraphSpacing}px`,
    "--viewer-panel-text": settings.theme === "dark" ? "#e5e7eb" : "#1f2937",
  } as Record<string, string>;
});

function sectionIndex(path: string) {
  return props.sections.findIndex((section) => section.path === path);
}

function getSectionElement(path: string) {
  return scrollRef.value?.querySelector<HTMLElement>(`[data-spine-path="${CSS.escape(path)}"]`) ?? null;
}

function getSectionBodyElement(path: string) {
  return getSectionElement(path)?.querySelector<HTMLElement>(".viewer-merged-body") ?? null;
}

function findSegmentElement(segmentNo: number) {
  return scrollRef.value?.querySelector<HTMLElement>(buildReaderSegmentSelector(segmentNo)) ?? null;
}

function waitForAnimationFrame() {
  return new Promise<void>((resolve) => window.requestAnimationFrame(() => resolve()));
}

function placeElement(element: HTMLElement, placement: Placement, smooth = false) {
  const container = scrollRef.value;
  if (!container) return;
  const viewport = container.getBoundingClientRect();
  const rect = element.getBoundingClientRect();
  if (placement === "reveal" && rect.top >= viewport.top && rect.bottom <= viewport.bottom) return;
  const offset = placement === "top" ? TOP_MARGIN_PX : placement === "section" ? 0 : viewport.height * (placement === "follow" ? FOLLOW_LINE : 0.35);
  const top = container.scrollTop + rect.top - viewport.top - offset;
  // A far jump is instant; animating across a chapter only blurs the text.
  const behavior = smooth && Math.abs(top - container.scrollTop) < viewport.height * 2 ? "smooth" : "auto";
  container.scrollTo({ top, behavior });
}

/** The first sentence anchor whose line is still below the top edge; this is the reading position. */
function findTopVisibleAnchor() {
  const container = scrollRef.value;
  if (!container) return null;
  const top = container.getBoundingClientRect().top + READING_LINE_PX;
  const anchors = container.querySelectorAll<HTMLElement>(SEGMENT_ANCHOR_SELECTOR);
  let low = 0;
  let high = anchors.length - 1;
  let found: HTMLElement | null = null;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (anchors[middle].getBoundingClientRect().bottom > top) {
      found = anchors[middle];
      high = middle - 1;
    } else {
      low = middle + 1;
    }
  }
  return found;
}

function findTopVisibleSectionPath() {
  const container = scrollRef.value;
  if (!container) return "";
  const top = container.getBoundingClientRect().top + READING_LINE_PX;
  for (const element of container.querySelectorAll<HTMLElement>("[data-spine-path]")) {
    if (element.getBoundingClientRect().bottom > top) return element.dataset.spinePath ?? "";
  }
  return "";
}

/** Keeps the element at the top of the viewport in place across a DOM or layout change. */
async function preserveViewportAnchor(change: () => void) {
  const container = scrollRef.value;
  const reference = findTopVisibleAnchor() ?? getSectionElement(findTopVisibleSectionPath());
  const before = reference?.getBoundingClientRect().top ?? null;
  change();
  await nextTick();
  applySegmentsToDocument();
  applySelectedSegment();
  if (!container || !reference || before === null || !reference.isConnected) return;
  const delta = reference.getBoundingClientRect().top - before;
  if (Math.abs(delta) >= 1) container.scrollTop += delta;
}

function emitVisibleState() {
  const anchor = findTopVisibleAnchor();
  const sectionPath = findTopVisibleSectionPath();
  const anchorPath = anchor?.closest<HTMLElement>("[data-spine-path]")?.dataset.spinePath ?? "";
  // An image-only section above the next sentence is the reading position itself.
  if (!anchor || (sectionPath && anchorPath !== sectionPath)) {
    if (sectionPath) emit("visible-segment", null, null, sectionPath);
  } else {
    emit("visible-segment", readReaderElementSegmentNo(anchor), readReaderElementSegmentUid(anchor), anchorPath);
  }
  void extendWindow(sectionIndex(sectionPath));
}

async function extendWindow(activeIndex: number) {
  const container = scrollRef.value;
  if (!container || activeIndex < 0 || navigating) return;
  let start = windowStart.value;
  let end = windowEnd.value;
  if (container.scrollTop + container.clientHeight * 2 > container.scrollHeight && end < props.sections.length - 1) end += 1;
  if (container.scrollTop < container.clientHeight && start > 0) start -= 1;
  while (end - start + 1 > MAX_RENDERED_SECTIONS) {
    if (activeIndex - start > end - activeIndex) start += 1;
    else end -= 1;
  }
  if (start === windowStart.value && end === windowEnd.value) return;
  await preserveViewportAnchor(() => {
    windowStart.value = start;
    windowEnd.value = end;
  });
}

function scheduleVisibleState() {
  if (navigating || visibleFrame) return;
  visibleFrame = window.requestAnimationFrame(() => {
    visibleFrame = 0;
    if (!navigating) emitVisibleState();
  });
}

function placementFor(source: ViewerNavigationSource): Placement {
  if (source === "playback") return "follow";
  if (source === "selection" || source === "search") return "reveal";
  return "top";
}

async function runNavigation(target: ViewerNavigationTarget) {
  if (props.playbackActive && (target.source === "toc" || target.source === "search")) followSuspended.value = true;
  const index = sectionIndex(target.path);
  if (index < 0) {
    positionLog.error("navigation-path-missing", { path: target.path, segmentNo: target.segmentNo, source: target.source });
    return;
  }
  navigating = true;
  try {
    if (index < windowStart.value || index > windowEnd.value) {
      windowStart.value = Math.max(0, index - 1);
      windowEnd.value = Math.min(props.sections.length - 1, index + 1);
    }
    await nextTick();
    applySegmentsToDocument();
    applySelectedSegment();
    await waitForAnimationFrame();
    const element = target.kind === "segment" && target.segmentNo !== null
      ? findSegmentElement(target.segmentNo)
      : getSectionElement(target.path);
    if (!element) {
      positionLog.error("navigation-element-missing", { path: target.path, segmentNo: target.segmentNo, source: target.source });
      return;
    }
    placeElement(element, target.kind === "segment" ? placementFor(target.source) : "section", target.source === "playback");
    await waitForAnimationFrame();
  } finally {
    navigating = false;
    emitVisibleState();
  }
}

const {
  applySegmentsToDocument,
  applySelectedSegment,
  handleSegmentClick,
  handleSegmentContextMenu,
  handleSegmentHover,
  handleSegmentHoverLeave,
} = useDomSegmentDecoration({
  scrollRef,
  getBookId: () => props.bookId,
  getDecoratedPaths: () => renderedSections.value.map((section) => section.path),
  getSectionBodyElement,
  getSelectedSegmentNo: () => props.selectedSegmentNo,
  getPlayingSegmentNo: () => props.playingSegmentNo,
  getScrappedSegmentNos: () => props.scrappedSegmentNos,
  getSearchHitSegmentNos: () => props.searchHitSegmentNos,
  getCurrentSearchSegmentNo: () => props.currentSearchSegmentNo,
  getActiveSegments: () => props.activeSegments,
  isTtsStatusEnabled: () => props.ttsStatusEnabled,
  isSegmentStatusEnabled: () => props.segmentStatusEnabled,
  onSegmentSelected: (segmentNo) => emit("segment-selected", segmentNo),
  onSegmentContextMenu: (payload) => emit("segment-context-menu", payload),
});

function followCurrentPlayback() {
  const segmentNo = normalizeViewerSegmentNo(props.playingSegmentNo);
  if (!props.viewerSettings.followPlaybackSegment || followSuspended.value || segmentNo === null || navigating) return;
  const element = findSegmentElement(segmentNo);
  if (element) {
    placeElement(element, "follow", true);
    return;
  }
  const path = resolveReaderPathForSegmentNo(segmentNo, props.segmentNoIndex);
  if (!path) {
    positionLog.error("playback-follow-path-missing", { segmentNo });
    return;
  }
  void runNavigation({ kind: "segment", path, segmentNo, source: "playback" });
}

function resumePlaybackFollow() {
  followSuspended.value = false;
  followCurrentPlayback();
}

/** Reading elsewhere while audio plays pauses following until the user asks to return. */
function suspendFollowForUserScroll() {
  if (props.playbackActive && props.viewerSettings.followPlaybackSegment) followSuspended.value = true;
}

function handleReaderKeydown(event: KeyboardEvent) {
  const container = scrollRef.value;
  if (!container || shouldIgnoreReaderKeyboardNavigation(event)) return;
  const page = container.clientHeight * 0.9;
  const steps: Record<string, number> = {
    PageDown: page, " ": page, PageUp: -page,
    ArrowDown: container.clientHeight * 0.1, ArrowUp: -container.clientHeight * 0.1,
  };
  const step = steps[event.key];
  if (step === undefined) return;
  event.preventDefault();
  suspendFollowForUserScroll();
  container.scrollBy({ top: step, behavior: "smooth" });
}

watch(
  () => [props.navigationTarget, props.sections] as const,
  ([target, sections]) => {
    if (!sections.length) return;
    void runNavigation(target ?? { kind: "path", path: sections[0].path, segmentNo: null, source: "document" });
  },
  { immediate: true },
);

watch(() => [props.playingSegmentNo, props.viewerSettings.followPlaybackSegment] as const, followCurrentPlayback);
watch(() => props.bookId, () => { followSuspended.value = false; });

watch(
  () => [
    props.viewerSettings.fontScale,
    props.viewerSettings.lineHeight,
    props.viewerSettings.contentMaxWidth,
    props.viewerSettings.paragraphSpacing,
    props.viewerSettings.fontFamily,
    props.viewerSettings.justifyText,
    props.viewerSettings.ignoreBookStyles,
  ] as const,
  () => { void preserveViewportAnchor(() => {}); },
);

watch(
  () => [
    props.activeSegments,
    props.scrappedSegmentNos,
    props.searchHitSegmentNos,
    props.currentSearchSegmentNo,
    props.ttsStatusEnabled,
    props.segmentStatusEnabled,
  ] as const,
  () => { void nextTick().then(applySegmentsToDocument); },
  { deep: true },
);

watch(
  () => [props.selectedSegmentNo, props.playingSegmentNo, props.scrappedSegmentNos, props.currentSearchSegmentNo, props.searchHitSegmentNos, props.ttsStatusEnabled] as const,
  () => { void nextTick().then(applySelectedSegment); },
);

onMounted(() => {
  const container = scrollRef.value!;
  window.addEventListener("keydown", handleReaderKeydown);
  container.addEventListener("click", handleSegmentClick);
  container.addEventListener("contextmenu", handleSegmentContextMenu);
  container.addEventListener("mousemove", handleSegmentHover, { passive: true });
  container.addEventListener("mouseleave", handleSegmentHoverLeave);
  container.addEventListener("wheel", suspendFollowForUserScroll, { passive: true });
});

onBeforeUnmount(() => {
  const container = scrollRef.value;
  window.removeEventListener("keydown", handleReaderKeydown);
  if (visibleFrame) window.cancelAnimationFrame(visibleFrame);
  container?.removeEventListener("click", handleSegmentClick);
  container?.removeEventListener("contextmenu", handleSegmentContextMenu);
  container?.removeEventListener("mousemove", handleSegmentHover);
  container?.removeEventListener("mouseleave", handleSegmentHoverLeave);
  container?.removeEventListener("wheel", suspendFollowForUserScroll);
  handleSegmentHoverLeave();
});
</script>

<template>
  <div class="relative h-full">
    <button
      v-if="followSuspended && viewerSettings.followPlaybackSegment && playbackActive"
      type="button"
      class="absolute bottom-6 left-1/2 z-30 -translate-x-1/2 rounded-full bg-primary px-4 py-2 text-xs font-semibold text-primary-foreground shadow"
      @click="resumePlaybackFollow"
    >
      {{ t("scrollSurface.returnToCurrentSentence") }}
    </button>
    <div
      ref="scrollRef"
      class="viewer-scroll h-full overflow-y-auto"
      @scroll.passive="scheduleVisibleState"
      @mousedown="(event) => { if (event.target === scrollRef) suspendFollowForUserScroll(); }"
    >
      <div
        class="viewer-column mx-auto my-3 rounded-md"
        :class="{ 'viewer-ignore-book-css': viewerSettings.ignoreBookStyles, 'viewer-justify': viewerSettings.justifyText }"
        :style="columnStyle"
      >
        <section v-for="section in renderedSections" :key="section.path" :data-spine-path="section.path">
          <div class="viewer-merged-body viewer-scroll-body prose prose-neutral leading-8" v-html="section.renderedHtml" />
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.viewer-scroll {
  scrollbar-width: thin;
}

.viewer-column {
  padding: 3rem 3rem 40vh;
}

.viewer-column section + section {
  padding-top: 3rem;
}

.viewer-scroll-body {
  max-width: none;
  color: var(--viewer-panel-text);
  font-family: var(--viewer-body-font-family);
  font-size: var(--viewer-body-font-size);
  line-height: var(--viewer-body-line-height);
}

.viewer-scroll-body :deep(img.fit:not(.reader-gaiji)) {
  display: block;
  width: auto;
  height: auto;
  max-width: 100% !important;
  max-height: 85vh !important;
  margin-inline: auto;
  object-fit: contain;
}
</style>
