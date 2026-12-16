import { t } from "../i18n";
import { computed, type Ref } from "vue";
import {
  resolveReaderBoundaryFirstSegmentNo,
  resolveReaderBoundaryLastSegmentNo,
  resolveReaderRangeEnd,
  resolveReaderRangeStart,
} from "../lib/readerLocation";
import type {
  ReaderDocumentPayload,
  ReaderSpineBoundary,
  ViewerChapter,
  ViewerPayload,
} from "../types/viewer";

type UseViewerProgressLabelsOptions = {
  viewer: Ref<ViewerPayload | null>;
  documentPayload: Ref<ReaderDocumentPayload | null>;
  sidebarChapters: Ref<ViewerChapter[]>;
  orderedSpinePaths: Ref<string[]>;
  spineBoundaries: Ref<Record<string, ReaderSpineBoundary>>;
  currentSegmentNo: Ref<number | null>;
  currentPath: Ref<string>;
  chapterPathBySectionPath: Ref<Record<string, string>>;
};

function getRangePercentValue(
  currentSegmentNo: number | null,
  startSegmentNo: number | null,
  endSegmentNo: number | null,
  options: { clamp?: boolean } = {},
) {
  if (currentSegmentNo === null || startSegmentNo === null || endSegmentNo === null || endSegmentNo < startSegmentNo) {
    return null;
  }
  if (!options.clamp && (currentSegmentNo < startSegmentNo || currentSegmentNo > endSegmentNo)) {
    return null;
  }
  const effectiveSegmentNo = options.clamp
    ? Math.min(Math.max(currentSegmentNo, startSegmentNo), endSegmentNo)
    : currentSegmentNo;
  return Math.min(
    100,
    Math.max(0, ((effectiveSegmentNo - startSegmentNo + 1) / (endSegmentNo - startSegmentNo + 1)) * 100),
  );
}

function getRangePercent(
  currentSegmentNo: number | null,
  startSegmentNo: number | null,
  endSegmentNo: number | null,
  options: { clamp?: boolean } = {},
) {
  const percent = getRangePercentValue(currentSegmentNo, startSegmentNo, endSegmentNo, options);
  if (percent === null) {
    return "-";
  }
  return `${percent.toFixed(1)}%`;
}

export function useViewerProgressLabels(options: UseViewerProgressLabelsOptions) {
  function formatChapterTitle(chapter: ViewerChapter | null | undefined, fallbackTitle: string) {
    if (!chapter) {
      return fallbackTitle;
    }
    const title = chapter.title || fallbackTitle;
    return chapter.index > 0 ? `${chapter.index}. ${title}` : title;
  }

  function getChapterStartSegmentNo(chapter: ViewerChapter | null | undefined) {
    return resolveReaderRangeStart(chapter?.range);
  }

  function getChapterEndSegmentNo(chapter: ViewerChapter | null | undefined) {
    const explicitEndSegmentNo = resolveReaderRangeEnd(chapter?.range);
    if (explicitEndSegmentNo !== null) {
      return explicitEndSegmentNo;
    }
    if (!chapter) {
      return null;
    }
    const chapterIndex = options.sidebarChapters.value.findIndex((item) => item.path === chapter.path);
    if (chapterIndex < 0) {
      return null;
    }
    const nextChapter = options.sidebarChapters.value[chapterIndex + 1];
    const nextChapterStartSegmentNo = getChapterStartSegmentNo(nextChapter);
    if (nextChapterStartSegmentNo === null) {
      return null;
    }
    return Math.max(1, nextChapterStartSegmentNo - 1);
  }

  function getDocumentStartSegmentNo() {
    const documentRangeStart = resolveReaderRangeStart(options.documentPayload.value?.document_segment_range);
    if (documentRangeStart !== null) {
      return documentRangeStart;
    }
    for (const path of options.orderedSpinePaths.value) {
      const startSegmentNo = resolveReaderBoundaryFirstSegmentNo(options.spineBoundaries.value[path]);
      if (startSegmentNo !== null) {
        return startSegmentNo;
      }
    }
    return null;
  }

  function getDocumentEndSegmentNo() {
    const documentRangeEnd = resolveReaderRangeEnd(options.documentPayload.value?.document_segment_range);
    if (documentRangeEnd !== null) {
      return documentRangeEnd;
    }
    for (const path of [...options.orderedSpinePaths.value].reverse()) {
      const endSegmentNo = resolveReaderBoundaryLastSegmentNo(options.spineBoundaries.value[path]);
      if (endSegmentNo !== null) {
        return endSegmentNo;
      }
    }
    return null;
  }

  const effectiveSelectedChapter = computed(() => {
    const currentSegmentNo = options.currentSegmentNo.value;
    if (currentSegmentNo !== null) {
      const matchedBySegment = findChapterBySegmentNo(currentSegmentNo);
      if (matchedBySegment) {
        return matchedBySegment;
      }
    }
    const currentPath = String(options.currentPath.value || "").trim();
    if (currentPath) {
      const chapterPath = options.chapterPathBySectionPath.value[currentPath] || currentPath;
      const matchedByPath = options.sidebarChapters.value.find((chapter) => chapter.path === chapterPath);
      if (matchedByPath) {
        return matchedByPath;
      }
    }
    return null;
  });

  const tocChapterProgress = computed<Record<string, string>>(() => {
    const documentStartSegmentNo = getDocumentStartSegmentNo();
    const documentEndSegmentNo = getDocumentEndSegmentNo();
    if (documentStartSegmentNo === null || documentEndSegmentNo === null) {
      return {};
    }

    return Object.fromEntries(
      options.sidebarChapters.value.map((chapter) => {
        const startSegmentNo = getChapterStartSegmentNo(chapter);
        const label = getRangePercent(startSegmentNo, documentStartSegmentNo, documentEndSegmentNo);
        return [chapter.path, label];
      }),
    );
  });

  function findChapterBySegmentNo(segmentNo: number) {
    return options.sidebarChapters.value.find((item) => {
      const startSegmentNo = getChapterStartSegmentNo(item);
      const endSegmentNo = getChapterEndSegmentNo(item);
      return startSegmentNo !== null &&
        segmentNo >= startSegmentNo &&
        (endSegmentNo === null || segmentNo <= endSegmentNo);
    }) ?? null;
  }

  function resolveChapterTitleBySegmentNo(segmentNo: number) {
    const chapter = findChapterBySegmentNo(segmentNo);
    return formatChapterTitle(chapter, options.viewer.value?.book.title || t("packageExport.text"));
  }

  function resolveChapterPercentLabelBySegmentNo(segmentNo: number) {
    const chapter = findChapterBySegmentNo(segmentNo);
    return getRangePercent(segmentNo, getChapterStartSegmentNo(chapter), getChapterEndSegmentNo(chapter), {
      clamp: true,
    });
  }

  function resolveDocumentPercentBySegmentNo(segmentNo: number) {
    return getRangePercent(segmentNo, getDocumentStartSegmentNo(), getDocumentEndSegmentNo(), { clamp: true });
  }

  return {
    effectiveSelectedChapter,
    resolveChapterPercentLabelBySegmentNo,
    resolveChapterTitleBySegmentNo,
    resolveDocumentPercentBySegmentNo,
    tocChapterProgress,
  };
}
