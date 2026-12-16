import { t } from "../i18n";
import type { Ref } from "vue";
import type { TtsSegmentViewItem } from "../components/viewer/ViewerWorkspaceProduction.types";
import {
  buildPathDecorationSignature,
  resolveSegmentStatusClass,
  SEGMENT_STATUS_CLASSES,
} from "../lib/readerSegmentDecorationState";
import {
  buildReaderSegmentSelector,
  readReaderElementSegmentNo,
  readReaderElementSegmentUid,
  writeReaderSegmentFragmentDataset,
} from "../lib/readerDomDataset";
import { normalizeViewerSegmentNo } from "../lib/readerLocation";
import { createViewerPositionLogger } from "../lib/viewerPositionDiagnostics";
import { useTooltipStore } from "../store/tooltipStore";

type UseDomSegmentDecorationOptions = {
  scrollRef: Ref<HTMLElement | null>;
  getBookId?: () => string;
  getDecoratedPaths: () => string[];
  getSectionBodyElement: (path: string) => HTMLElement | null;
  getSelectedSegmentNo: () => number | null;
  getPlayingSegmentNo: () => number | null;
  getScrappedSegmentNos?: () => Set<number>;
  getSearchHitSegmentNos?: () => Set<number>;
  getCurrentSearchSegmentNo?: () => number | null;
  getActiveSegments: () => TtsSegmentViewItem[];
  isTtsStatusEnabled: () => boolean;
  isSegmentStatusEnabled: () => boolean;
  onSegmentSelected: (segmentNo: number | null) => void;
  onSegmentContextMenu?: (payload: {
    segmentNo: number;
    segmentUid: string | null;
    text: string;
    x: number;
    y: number;
  }) => void;
};

type DecoratedPathState = {
  sectionBodyElement: HTMLElement;
  signature: string;
  fragmentRefsBySegmentNo: Map<number, HTMLElement[]>;
};

const SEGMENT_FRAGMENT_CLASS = "reader-segment-fragment";
const SEGMENT_INTERACTIVE_CLASS = "reader-segment-interactive";
const SEGMENT_HOVERED_CLASS = "reader-segment-hovered";
const SEGMENT_SELECTED_CLASS = "reader-segment-selected";
const SEGMENT_PLAYING_CLASS = "reader-segment-playing";
const SEGMENT_SCRAPPED_CLASS = "reader-segment-scrapped";
const SEGMENT_SEARCH_HIT_CLASS = "reader-segment-search-hit";
const SEGMENT_SEARCH_CURRENT_CLASS = "reader-segment-search-current";
const PLAYING_SEGMENT_FRAGMENT_CLASS = "reader-playing-segment-fragment";
const SEGMENT_TEXT_ATTR = "data-segment-text";
const SKIP_TEXT_TAGS = new Set(["script", "style", "rt", "rp"]);

function getSegmentNo(segment: Pick<TtsSegmentViewItem, "segment_no">) {
  return normalizeViewerSegmentNo(segment.segment_no);
}

function getBackendAnchoredBlocks(sectionBodyElement: HTMLElement) {
  const blocks = new Map<number, HTMLElement>();
  for (const element of sectionBodyElement.querySelectorAll<HTMLElement>("[data-reader-block-index]")) {
    const blockIndex = Number(element.dataset.readerBlockIndex);
    if (!Number.isFinite(blockIndex) || blocks.has(blockIndex)) {
      continue;
    }
    blocks.set(blockIndex, element);
  }
  return blocks;
}

function collectBlockTextNodes(block: HTMLElement) {
  const walker = window.document.createTreeWalker(
    block,
    NodeFilter.SHOW_TEXT,
    {
      acceptNode(node) {
        if (!node.nodeValue || !node.nodeValue.length) return NodeFilter.FILTER_REJECT;
        const parentElement = node.parentElement;
        if (!parentElement) return NodeFilter.FILTER_REJECT;
        const tagName = parentElement.tagName.toLowerCase();
        if (SKIP_TEXT_TAGS.has(tagName)) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    },
  );

  const entries: Array<{ node: Text; text: string; start: number; end: number }> = [];
  let cursor = 0;
  let currentNode = walker.nextNode();
  while (currentNode) {
    const text = currentNode.nodeValue || "";
    const start = cursor;
    const end = start + text.length;
    entries.push({ node: currentNode as Text, text, start, end });
    cursor = end;
    currentNode = walker.nextNode();
  }

  const fullText = entries.map((entry) => entry.text).join("");
  const leadingTrimLength = (fullText.match(/^\s*/) || [""])[0].length;
  return {
    entries,
    leadingTrimLength,
  };
}

function splitTextNodeForRange(node: Text, localStart: number, localEnd: number) {
  let targetNode = node;
  if (localStart > 0) {
    targetNode = targetNode.splitText(localStart);
  }
  const segmentLength = Math.max(0, localEnd - localStart);
  if (segmentLength < (targetNode.nodeValue ?? "").length) {
    targetNode.splitText(segmentLength);
  }
  return targetNode;
}

export function useDomSegmentDecoration(options: UseDomSegmentDecorationOptions) {
  const tooltipStore = useTooltipStore();
  const decoratedSegmentPaths = new Set<string>();
  const decoratedPathState = new Map<string, DecoratedPathState>();
  const fragmentRefsBySegmentNo = new Map<number, HTMLElement[]>();
  let appliedSelectedSegmentNo: number | null = null;
  let appliedPlayingSegmentNo: number | null = null;
  let appliedScrappedSegmentNos = new Set<number>();
  let appliedSearchHitSegmentNos = new Set<number>();
  let appliedCurrentSearchSegmentNo: number | null = null;

  const positionLog = createViewerPositionLogger(() => ({
    bookId: options.getBookId?.(),
  }));
  let hoveredSegmentNo: number | null = null;

  function unwrapSegmentFragments(sectionElement: HTMLElement) {
    const fragments = Array.from(sectionElement.querySelectorAll(`.${SEGMENT_FRAGMENT_CLASS}`));
    for (const fragment of fragments) {
      const parent = fragment.parentNode;
      if (!parent) continue;
      const originalText = fragment.getAttribute(SEGMENT_TEXT_ATTR) ?? fragment.textContent ?? "";
      parent.replaceChild(window.document.createTextNode(originalText), fragment);
      if (parent.nodeType === Node.ELEMENT_NODE) {
        (parent as Element).normalize();
      }
    }
    for (const rubyElement of sectionElement.querySelectorAll<HTMLElement>("ruby")) {
      rubyElement.classList.remove(...SEGMENT_STATUS_CLASSES);
    }
  }

  function unwrapPlayingSegmentFragments(rootElement: HTMLElement) {
    const fragments = Array.from(rootElement.querySelectorAll(`.${PLAYING_SEGMENT_FRAGMENT_CLASS}`));
    for (const fragment of fragments) {
      const parent = fragment.parentNode;
      if (!parent) continue;
      parent.replaceChild(window.document.createTextNode(fragment.textContent ?? ""), fragment);
      if (parent.nodeType === Node.ELEMENT_NODE) {
        (parent as Element).normalize();
      }
    }
  }

  function resetFragmentRefCache() {
    fragmentRefsBySegmentNo.clear();
  }

  function registerFragmentRef(segmentNo: number, fragment: HTMLElement) {
    const existing = fragmentRefsBySegmentNo.get(segmentNo);
    if (existing) {
      existing.push(fragment);
      return;
    }
    fragmentRefsBySegmentNo.set(segmentNo, [fragment]);
  }

  function getAllFragmentRefs() {
    return [...fragmentRefsBySegmentNo.values()].flat();
  }

  function mergePathFragmentRefs(pathFragmentRefsBySegmentNo: Map<number, HTMLElement[]>) {
    for (const [segmentNo, fragments] of pathFragmentRefsBySegmentNo.entries()) {
      for (const fragment of fragments) {
        registerFragmentRef(segmentNo, fragment);
      }
    }
  }

  function toggleFragmentClass(segmentNo: number | null, className: string, enabled: boolean) {
    if (segmentNo === null) return;
    for (const fragment of fragmentRefsBySegmentNo.get(segmentNo) || []) {
      fragment.classList.toggle(className, enabled);
    }
  }

  function toggleSegmentAnchorClass(segmentNo: number | null, enabled: boolean) {
    if (segmentNo === null || !options.scrollRef.value) return;
    const normalizedSegmentNo = Math.max(1, Math.round(Number(segmentNo)));
    if (!Number.isFinite(normalizedSegmentNo)) return;
    const selector = buildReaderSegmentSelector(normalizedSegmentNo);
    for (const anchor of options.scrollRef.value.querySelectorAll<HTMLElement>(selector)) {
      unwrapPlayingSegmentFragments(anchor);
      if (!enabled) continue;
      const walker = window.document.createTreeWalker(
        anchor,
        NodeFilter.SHOW_TEXT,
        {
          acceptNode(node) {
            if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
            const parentElement = node.parentElement;
            if (!parentElement) return NodeFilter.FILTER_REJECT;
            if (SKIP_TEXT_TAGS.has(parentElement.tagName.toLowerCase())) {
              return NodeFilter.FILTER_REJECT;
            }
            if (parentElement.closest(`.${SEGMENT_FRAGMENT_CLASS}`)) {
              return NodeFilter.FILTER_REJECT;
            }
            return NodeFilter.FILTER_ACCEPT;
          },
        },
      );
      const textNodes: Text[] = [];
      let currentNode = walker.nextNode();
      while (currentNode) {
        textNodes.push(currentNode as Text);
        currentNode = walker.nextNode();
      }
      for (const textNode of textNodes) {
        const wrapper = window.document.createElement("span");
        wrapper.className = PLAYING_SEGMENT_FRAGMENT_CLASS;
        wrapper.append(window.document.createTextNode(textNode.nodeValue ?? ""));
        textNode.parentNode?.replaceChild(wrapper, textNode);
      }
    }
  }

  function togglePlayingClass(segmentNo: number | null, enabled: boolean) {
    toggleFragmentClass(segmentNo, SEGMENT_PLAYING_CLASS, enabled);
    toggleSegmentAnchorClass(segmentNo, enabled);
  }

  function applySearchSegments() {
    const nextHitSegmentNos = options.getSearchHitSegmentNos?.() ?? new Set<number>();
    const normalizedHitSegmentNos = new Set<number>();
    for (const segmentNo of nextHitSegmentNos) {
      const normalizedSegmentNo = Number(segmentNo);
      if (Number.isFinite(normalizedSegmentNo)) {
        normalizedHitSegmentNos.add(Math.max(1, Math.round(normalizedSegmentNo)));
      }
    }
    const normalizedCurrentSearchSegmentNo = Number(options.getCurrentSearchSegmentNo?.() ?? null);
    const nextCurrentSearchSegmentNo = Number.isFinite(normalizedCurrentSearchSegmentNo)
      ? Math.max(1, Math.round(normalizedCurrentSearchSegmentNo))
      : null;

    for (const segmentNo of appliedSearchHitSegmentNos) {
      if (!normalizedHitSegmentNos.has(segmentNo)) {
        toggleFragmentClass(segmentNo, SEGMENT_SEARCH_HIT_CLASS, false);
      }
    }
    for (const segmentNo of normalizedHitSegmentNos) {
      if (!appliedSearchHitSegmentNos.has(segmentNo)) {
        toggleFragmentClass(segmentNo, SEGMENT_SEARCH_HIT_CLASS, true);
      }
    }
    appliedSearchHitSegmentNos = normalizedHitSegmentNos;

    if (appliedCurrentSearchSegmentNo !== nextCurrentSearchSegmentNo) {
      toggleFragmentClass(appliedCurrentSearchSegmentNo, SEGMENT_SEARCH_CURRENT_CLASS, false);
      toggleFragmentClass(nextCurrentSearchSegmentNo, SEGMENT_SEARCH_CURRENT_CLASS, true);
      appliedCurrentSearchSegmentNo = nextCurrentSearchSegmentNo;
    }
  }

  function applyScrappedSegments() {
    const nextScrappedSegmentNos = options.getScrappedSegmentNos?.() ?? new Set<number>();
    const normalizedScrappedSegmentNos = new Set<number>();
    for (const segmentNo of nextScrappedSegmentNos) {
      const normalizedSegmentNo = Number(segmentNo);
      if (Number.isFinite(normalizedSegmentNo)) {
        normalizedScrappedSegmentNos.add(Math.max(1, Math.round(normalizedSegmentNo)));
      }
    }
    for (const segmentNo of appliedScrappedSegmentNos) {
      if (!normalizedScrappedSegmentNos.has(segmentNo)) {
        toggleFragmentClass(segmentNo, SEGMENT_SCRAPPED_CLASS, false);
      }
    }
    for (const segmentNo of normalizedScrappedSegmentNos) {
      toggleFragmentClass(segmentNo, SEGMENT_SCRAPPED_CLASS, true);
    }
    appliedScrappedSegmentNos = normalizedScrappedSegmentNos;
  }

  function applySelectedSegment() {
    const normalizedSelectedSegmentNo = Number(options.getSelectedSegmentNo());
    const normalizedPlayingSegmentNo = Number(options.getPlayingSegmentNo());
    const nextSelectedSegmentNo =
      options.isTtsStatusEnabled() && Number.isFinite(normalizedSelectedSegmentNo)
        ? normalizedSelectedSegmentNo
        : null;
    const nextPlayingSegmentNo =
      Number.isFinite(normalizedPlayingSegmentNo)
        ? normalizedPlayingSegmentNo
        : null;

    if (appliedSelectedSegmentNo !== nextSelectedSegmentNo) {
      toggleFragmentClass(appliedSelectedSegmentNo, SEGMENT_SELECTED_CLASS, false);
      toggleFragmentClass(nextSelectedSegmentNo, SEGMENT_SELECTED_CLASS, true);
      appliedSelectedSegmentNo = nextSelectedSegmentNo;
    }
    if (appliedPlayingSegmentNo !== nextPlayingSegmentNo) {
      togglePlayingClass(appliedPlayingSegmentNo, false);
      togglePlayingClass(nextPlayingSegmentNo, true);
      appliedPlayingSegmentNo = nextPlayingSegmentNo;
    }
    applyScrappedSegments();
    applySearchSegments();
  }

  function unwrapSegmentPaths(paths: Iterable<string>) {
    for (const path of paths) {
      const sectionBodyElement = options.getSectionBodyElement(path);
      if (!sectionBodyElement) continue;
      unwrapSegmentFragments(sectionBodyElement);
      decoratedPathState.delete(path);
    }
  }

  function applySegmentsToDocument() {
    if (!options.scrollRef.value) {
      applySelectedSegment();
      return;
    }

    const nextDecoratedPaths = new Set(options.getDecoratedPaths().filter(Boolean));
    const pathsToClear = [...decoratedSegmentPaths].filter((path) => !nextDecoratedPaths.has(path));
    unwrapSegmentPaths(pathsToClear);
    for (const path of pathsToClear) {
      decoratedSegmentPaths.delete(path);
    }

    resetFragmentRefCache();
    const hasSearchHighlights = Boolean(options.getCurrentSearchSegmentNo?.() ?? options.getSearchHitSegmentNos?.().size);
    if (!options.isTtsStatusEnabled() && !options.isSegmentStatusEnabled() && !hasSearchHighlights) {
      unwrapSegmentPaths(decoratedSegmentPaths);
      decoratedSegmentPaths.clear();
      handleSegmentHoverLeave();
      applySelectedSegment();
      return;
    }

    const segmentsByPath = new Map<string, TtsSegmentViewItem[]>();
    for (const segment of options.getActiveSegments()) {
      const path = typeof segment.path === "string" ? segment.path : "";
      const blockIndex = Number(segment.block_index);
      const textStart = Number(segment.text_start);
      const textEnd = Number(segment.text_end);
      if (!path || !Number.isFinite(blockIndex) || !Number.isFinite(textStart) || !Number.isFinite(textEnd)) {
        continue;
      }
      const bucket = segmentsByPath.get(path) || [];
      bucket.push(segment);
      segmentsByPath.set(path, bucket);
    }

    for (const path of nextDecoratedPaths) {
      const segmentsForPath = segmentsByPath.get(path) || [];
      const sectionBodyElement = options.getSectionBodyElement(path);
      if (!sectionBodyElement) {
        decoratedPathState.delete(path);
        continue;
      }
      const signature = buildPathDecorationSignature(
        path,
        segmentsForPath,
        options.isTtsStatusEnabled(),
        options.isSegmentStatusEnabled(),
      );
      const cachedState = decoratedPathState.get(path);
      if (
        cachedState &&
        cachedState.sectionBodyElement === sectionBodyElement &&
        cachedState.signature === signature
      ) {
        mergePathFragmentRefs(cachedState.fragmentRefsBySegmentNo);
        decoratedSegmentPaths.add(path);
        continue;
      }

      unwrapSegmentFragments(sectionBodyElement);
      const backendAnchoredBlocks = getBackendAnchoredBlocks(sectionBodyElement);
      const segmentsByBlock = new Map<number, TtsSegmentViewItem[]>();
      const pathFragmentRefsBySegmentNo = new Map<number, HTMLElement[]>();
      for (const segment of segmentsForPath) {
        const blockIndex = Number(segment.block_index);
        if (!Number.isFinite(blockIndex)) continue;
        const bucket = segmentsByBlock.get(blockIndex) || [];
        bucket.push(segment);
        segmentsByBlock.set(blockIndex, bucket);
      }

      for (const [blockIndex, segments] of segmentsByBlock.entries()) {
        const block = backendAnchoredBlocks.get(blockIndex);
        if (!block) {
          positionLog.warn("segment-block-anchor-missing", {
            path,
            blockIndex,
            segmentNos: segments.map((segment) => getSegmentNo(segment)),
            anchoredBlockCount: backendAnchoredBlocks.size,
          });
          continue;
        }
        const blockInfo = collectBlockTextNodes(block);
        const normalizedSegments = [...segments].sort(
          (left, right) => Number(right.text_start || 0) - Number(left.text_start || 0),
        );

        for (const segment of normalizedSegments) {
          const rawStart = blockInfo.leadingTrimLength + Number(segment.text_start || 0);
          const rawEnd = blockInfo.leadingTrimLength + Number(segment.text_end || 0);
          if (!Number.isFinite(rawStart) || !Number.isFinite(rawEnd) || rawEnd <= rawStart) {
            continue;
          }

          for (const entry of blockInfo.entries) {
            const overlapStart = Math.max(rawStart, entry.start);
            const overlapEnd = Math.min(rawEnd, entry.end);
            if (overlapEnd <= overlapStart) continue;

            const localStart = overlapStart - entry.start;
            const localEnd = overlapEnd - entry.start;
            const targetNode = splitTextNodeForRange(entry.node, localStart, localEnd);
            const wrapper = window.document.createElement("span");
            wrapper.className = SEGMENT_FRAGMENT_CLASS;
            if (options.isSegmentStatusEnabled()) {
              const statusClass = resolveSegmentStatusClass(segment);
              if (statusClass) {
                wrapper.classList.add(statusClass);
              }
            }
            if (options.isTtsStatusEnabled()) {
              wrapper.classList.add(SEGMENT_INTERACTIVE_CLASS);
            }
            const segmentNo = getSegmentNo(segment);
            if (segmentNo === null) continue;
            writeReaderSegmentFragmentDataset(wrapper, {
              segmentNo,
              segmentUid: segment.segment_uid,
              blockIndex: segment.block_index,
              sentenceIndex: segment.sentence_index,
            });
            const fragmentText = targetNode.nodeValue || "";
            wrapper.setAttribute(SEGMENT_TEXT_ATTR, fragmentText);
            wrapper.append(window.document.createTextNode(fragmentText));
            registerFragmentRef(segmentNo, wrapper);
            const existingPathRefs = pathFragmentRefsBySegmentNo.get(segmentNo) || [];
            existingPathRefs.push(wrapper);
            pathFragmentRefsBySegmentNo.set(segmentNo, existingPathRefs);
            targetNode.parentNode?.replaceChild(wrapper, targetNode);
          }
        }
      }
      decoratedPathState.set(path, {
        sectionBodyElement,
        signature,
        fragmentRefsBySegmentNo: pathFragmentRefsBySegmentNo,
      });
      decoratedSegmentPaths.add(path);
    }

    applySelectedSegment();
  }

  function handleSegmentClick(event: Event) {
    // EPUB links (e.g. headings linking back to the TOC page) would navigate the app window away.
    if (event.target instanceof Element && event.target.closest("a[href]")) event.preventDefault();
    if (!options.isTtsStatusEnabled()) return;
    const target = event.target instanceof Element ? event.target.closest(`.${SEGMENT_FRAGMENT_CLASS}`) : null;
    if (!target) {
      options.onSegmentSelected(null);
      return;
    }
    if (!(target as HTMLElement).closest(".viewer-merged-body")) return;
    const existingSelection = window.getSelection();
    if (existingSelection && !existingSelection.isCollapsed) return;
    const segmentNo = readReaderElementSegmentNo(target as HTMLElement);
    if (segmentNo === null) return;
    options.onSegmentSelected(segmentNo);
  }

  function handleSegmentContextMenu(event: MouseEvent) {
    const target = event.target instanceof Element ? event.target.closest(`.${SEGMENT_FRAGMENT_CLASS}`) : null;
    if (!target || !(target as HTMLElement).closest(".viewer-merged-body")) return;
    const segmentNo = readReaderElementSegmentNo(target as HTMLElement);
    if (segmentNo === null) return;
    event.preventDefault();
    options.onSegmentContextMenu?.({
      segmentNo,
      segmentUid: readReaderElementSegmentUid(target as HTMLElement),
      text: (target as HTMLElement).getAttribute(SEGMENT_TEXT_ATTR) ?? (target as HTMLElement).textContent ?? "",
      x: event.clientX,
      y: event.clientY,
    });
  }

  function clearHoveredSegment() {
    toggleFragmentClass(hoveredSegmentNo, SEGMENT_HOVERED_CLASS, false);
    hoveredSegmentNo = null;
  }

  function handleSegmentHover(event: MouseEvent) {
    if (!options.isTtsStatusEnabled()) {
      clearHoveredSegment();
      tooltipStore.hideTooltip();
      return;
    }
    const target = event.target instanceof Element ? event.target.closest(`.${SEGMENT_FRAGMENT_CLASS}`) : null;
    if (!target) {
      clearHoveredSegment();
      tooltipStore.hideTooltip();
      return;
    }
    if (!(target as HTMLElement).closest(".viewer-merged-body")) {
      clearHoveredSegment();
      tooltipStore.hideTooltip();
      return;
    }
    const segmentNo = readReaderElementSegmentNo(target as HTMLElement);
    if (segmentNo === null) {
      clearHoveredSegment();
      tooltipStore.hideTooltip();
      return;
    }
    if (hoveredSegmentNo === segmentNo) {
      return;
    }
    toggleFragmentClass(hoveredSegmentNo, SEGMENT_HOVERED_CLASS, false);
    hoveredSegmentNo = segmentNo;
    toggleFragmentClass(hoveredSegmentNo, SEGMENT_HOVERED_CLASS, true);
    tooltipStore.showTooltip({
      text: t("tocSidebar.segmentNumber", segmentNo),
      x: event.clientX,
      y: event.clientY,
    });
  }

  function handleSegmentHoverLeave() {
    clearHoveredSegment();
    tooltipStore.hideTooltip();
  }

  return {
    applySegmentsToDocument,
    applySelectedSegment,
    getAllFragmentRefs,
    handleSegmentClick,
    handleSegmentContextMenu,
    handleSegmentHover,
    handleSegmentHoverLeave,
  };
}
