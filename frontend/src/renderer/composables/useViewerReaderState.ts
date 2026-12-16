import { t } from "../i18n";
import { computed, ref, shallowRef, watch, type ComputedRef, type Ref } from "vue";
import { createViewerPositionLogger } from "../lib/viewerPositionDiagnostics";
import {
  normalizeViewerSegmentNo,
  readerBoundaryHasSegments,
  resolveReaderBoundaryFirstSegmentNo,
  resolveReaderRangeStart,
} from "../lib/readerLocation";
import type { BookReadingProgress } from "../store/viewerProgressStore";
import { getListeningRecord } from "../lib/listeningState";
import type { SharedReadingPosition } from "../store/viewerProgressStore";
import type { ReaderNavigationTarget, ViewerPayload, ViewerChapter } from "../types/viewer";
import type { ViewerNavigationSource, ViewerNavigationTarget } from "../types/viewerNavigation";
import { viewerFontFamilyCssMap, viewerThemeSurfaceMap, type ViewerSettings } from "../types/viewerSettings";

type ViewerProgressStoreLike = {
  getBookProgress: (bookId: string) => BookReadingProgress | null;
  updateBookProgress: (bookId: string, patch: Partial<BookReadingProgress>) => void;
};

type ResolvedSegmentUidLocation = {
  path: string;
  segmentNo: number;
};

type UseViewerReaderStateOptions = {
  bookId: ComputedRef<string>;
  viewerSettings: Ref<ViewerSettings>;
  viewerProgressStore: ViewerProgressStoreLike;
  resolveSegmentLocationByUid?: (segmentUid: string | null | undefined) => ResolvedSegmentUidLocation | null;
  viewerPayloadOverride: ComputedRef<ViewerPayload | null>;
};

type FocusLocationInput = {
  path: string;
  segmentNo?: number | null;
  segmentUid?: string | null;
  source?: ViewerNavigationSource;
  preserveProgress?: boolean;
};

export function useViewerReaderState(options: UseViewerReaderStateOptions) {
  const viewer = shallowRef<ViewerPayload | null>(null);
  const readingRestoreError = ref("");
  function acceptCurrentReadingPosition() { readingRestoreError.value = ""; }
  const pendingNavigationTarget = ref<ViewerNavigationTarget | null>(null);

  const positionLog = createViewerPositionLogger(() => ({
    bookId: options.bookId.value,
  }));

  const chapters = computed(() => viewer.value?.chapters ?? []);
  const sidebarChapters = computed<ViewerChapter[]>(() => chapters.value.map(chapter =>
    chapter.source === "unlisted_body"
      ? { ...chapter, title: chapters.value.some(item => item.chapter_uid && item !== chapter) ? t("library.front") : t("packageExport.text") }
      : chapter,
  ));

  function isSegmentlessReaderPath(payload: ViewerPayload, path: string) {
    const normalizedPath = String(path || "").trim();
    if (!normalizedPath || !(payload.spine_paths ?? []).includes(normalizedPath)) {
      return false;
    }
    return !readerBoundaryHasSegments(payload.spine_boundaries?.[normalizedPath]);
  }

  function resolveIngressTargetSegmentNo(path: string) {
    const normalizedPath = String(path || "").trim();
    if (!normalizedPath) {
      return null;
    }
    const directChapter = chapters.value.find((chapter) => chapter.path === normalizedPath);
    const chapterSegmentNo = resolveReaderRangeStart(directChapter?.range);
    if (chapterSegmentNo !== null) return chapterSegmentNo;
    return resolveReaderBoundaryFirstSegmentNo(viewer.value?.spine_boundaries?.[normalizedPath]);
  }

  function normalizeBackendNavigationTarget(
    target: ReaderNavigationTarget | null | undefined,
    source: ViewerNavigationSource,
  ): FocusLocationInput | null {
    const path = String(target?.path || "").trim();
    if (!path) return null;
    const segmentNo = normalizeViewerSegmentNo(target?.segment_no);
    return {
      path,
      segmentNo,
      segmentUid: String(target?.segment_uid || "").trim() || null,
      source,
    };
  }

  const readerShellBackground = computed(() => {
    return viewerThemeSurfaceMap[options.viewerSettings.value.theme].shell;
  });
  const readerShellFontFamily = computed(() => {
    return viewerFontFamilyCssMap[options.viewerSettings.value.fontFamily];
  });

  function createNavigationTarget(input: {
    path: string;
    segmentNo?: number | null;
    segmentUid?: string | null;
    source?: ViewerNavigationSource;
  }): ViewerNavigationTarget | null {
    const path = String(input.path || "").trim();
    if (!path) return null;
    const segmentNo = normalizeViewerSegmentNo(input.segmentNo);
    const segmentUid = String(input.segmentUid || "").trim() || null;
    return {
      kind: segmentNo !== null ? "segment" : "path",
      path,
      segmentNo,
      segmentUid,
      source: input.source ?? "document",
    };
  }

  function persistReadingProgress(
    path: string,
    segmentNo: number | null = null,
    segmentUid: string | null = null,
  ) {
    if (readingRestoreError.value) return;
    if (!options.bookId.value) return;
    const normalizedPath = String(path || "").trim();
    if (!normalizedPath) return;
    const normalizedSegmentUid = String(segmentUid || "").trim();

    options.viewerProgressStore.updateBookProgress(options.bookId.value, {
      path: normalizedPath,
      segmentNo: normalizeViewerSegmentNo(segmentNo) ?? undefined,
      segmentUid: normalizedSegmentUid || undefined,
    });
  }

  function focusResolvedLocation(input: FocusLocationInput) {
    const normalizedPath = String(input.path || "").trim();
    if (!normalizedPath) return false;
    const target = createNavigationTarget({
      path: normalizedPath,
      segmentNo: input.segmentNo,
      segmentUid: input.segmentUid,
      source: input.source,
    });
    if (!target) return false;
    pendingNavigationTarget.value = target;

    if (input.preserveProgress !== false && target.segmentUid) {
      persistReadingProgress(target.path, target.segmentNo, target.segmentUid ?? null);
    }

    return true;
  }

  function focusLocation(input: FocusLocationInput) {
    const normalizedPath = String(input.path || "").trim();
    if (!normalizedPath) return false;
    const explicitSegmentNo = normalizeViewerSegmentNo(input.segmentNo);
    const normalizedSegmentNo =
      explicitSegmentNo === null ? resolveIngressTargetSegmentNo(normalizedPath) : explicitSegmentNo;
    return focusResolvedLocation({
      ...input,
      path: normalizedPath,
      segmentNo: normalizedSegmentNo,
    });
  }

  // Path ingress is still needed for TOC clicks, but it terminates immediately
  // into segment-first navigation instead of becoming reader state.
  function focusPathIngress(path: string, options?: Omit<FocusLocationInput, "path" | "segmentNo">) {
    return focusLocation({
      path,
      ...options,
    });
  }
  function selectChapter(chapter: ViewerChapter) {
    const backendNavigationTarget = normalizeBackendNavigationTarget(chapter.navigation, "toc");
    if (backendNavigationTarget) {
      return focusResolvedLocation(backendNavigationTarget);
    }
    positionLog.warn("chapter-navigation-missing", {
      path: chapter.path,
      index: chapter.index,
    });
    return false;
  }

  function applyViewerPayload(payload: ViewerPayload | null) {
    readingRestoreError.value = "";
    if (!payload) {
      viewer.value = null;
      pendingNavigationTarget.value = null;
      return;
    }

    viewer.value = payload;
    const savedProgress = options.viewerProgressStore.getBookProgress(options.bookId.value);
    const savedSegmentLocationByUid = options.resolveSegmentLocationByUid?.(savedProgress?.segmentUid) ?? null;
    const savedSegmentlessPath =
      savedProgress?.segmentUid
        ? ""
        : isSegmentlessReaderPath(payload, savedProgress?.path ?? "")
          ? String(savedProgress?.path || "").trim()
          : "";
    const backendInitialNavigationTarget = normalizeBackendNavigationTarget(payload.initial_navigation, "document");
    const initialLocation = savedSegmentLocationByUid?.path ||
      savedSegmentlessPath ||
      backendInitialNavigationTarget?.path ||
      "";
    const [initialPath] = initialLocation.split("#");
    const initialTargetSegmentNo =
      backendInitialNavigationTarget?.segmentNo ??
      resolveReaderBoundaryFirstSegmentNo(payload.spine_boundaries?.[initialPath]);
    if (savedProgress?.segmentUid && savedSegmentLocationByUid === null) {
      positionLog.warn("saved-progress-segment-uid-unresolved", {
        segmentUid: savedProgress.segmentUid,
      });
      readingRestoreError.value = t("readerState.savedSentenceMissingInThisVersion");
    }
    if (
      savedSegmentLocationByUid === null &&
      initialTargetSegmentNo === null &&
      readerBoundaryHasSegments(payload.spine_boundaries?.[initialPath])
    ) {
      positionLog.warn("initial-segment-target-missing", {
        initialPath,
        initialTargetSegmentNo: backendInitialNavigationTarget?.segmentNo ?? null,
      });
    }
    const targetPath = savedSegmentLocationByUid?.path || savedSegmentlessPath || initialPath;
    const targetSegmentNo =
      savedSegmentLocationByUid?.segmentNo ??
      (savedSegmentlessPath ? null : initialTargetSegmentNo);
    const targetSegmentUid =
      savedSegmentLocationByUid
        ? savedProgress?.segmentUid ?? null
        : savedSegmentlessPath
          ? null
          : backendInitialNavigationTarget?.segmentUid ?? null;
    pendingNavigationTarget.value = createNavigationTarget({
      path: targetPath,
      segmentNo: targetSegmentNo,
      segmentUid: targetSegmentUid,
      source: savedSegmentLocationByUid || savedSegmentlessPath ? "restore" : "document",
    });
  }

  watch(
    () => [options.bookId.value, options.viewerPayloadOverride.value] as const,
    ([bookId, payload]) => {
      const requestedBookId = String(bookId || "").trim();
      const payloadBookId = String(payload?.book?.id || "").trim();
      applyViewerPayload(requestedBookId && payloadBookId === requestedBookId ? payload : null);
    },
    { immediate: true },
  );

  // A remote/current sentence uses the same UID resolver and explicit missing-UID error as restart restore.
  // Local moves save their layout first, so they never trigger a second navigation here.
  watch(
    () => getListeningRecord<SharedReadingPosition>(options.bookId.value, "reading/current"),
    (reading) => {
      const progress = options.viewerProgressStore.getBookProgress(options.bookId.value);
      if (viewer.value && reading && progress?.path === "" && progress.segmentUid === reading.segment_uid) {
        applyViewerPayload(viewer.value);
      }
    },
  );

  return {
    readingRestoreError,
    acceptCurrentReadingPosition,
    focusLocation,
    focusPathIngress,
    pendingNavigationTarget,
    persistReadingProgress,
    readerShellBackground,
    readerShellFontFamily,
    selectChapter,
    sidebarChapters,
    viewer,
  };
}
