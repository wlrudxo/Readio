import { t } from "../i18n";
import { computed, ref, shallowRef, watch, type Ref } from "vue";
import type { TtsJobManifestSummary, TtsSegmentViewItem } from "../components/viewer/ViewerWorkspaceProduction.types";
import { fetchJson, type ChapterSegmentRange, type GeneratedAudioSummary } from "../lib/api";
import { getTtsModel } from "../lib/ttsModels";
import { normalizeViewerSegmentNo } from "../lib/readerLocation";
import { runTtsStreamJob } from "../lib/ttsStreamJob";
import {
  buildTtsGenerationPlanSettings,
  buildTtsGenerationStatusQuery,
  buildTtsProjectGenerationRequestSettings,
} from "../lib/ttsRequest";
import { waitForTtsRulesSave } from "../components/viewer/useProductionTtsRules";
import { useConfirmStore } from "../store/confirmStore";
import { useToastStore } from "../store/toastStore";
import type { TtsAppSettings } from "../store/appSettingsStore";

type TtsGenerationWarning = {
  type?: string;
  segment_no?: number;
  duration_ms?: number;
  limit_ms?: number;
  message?: string;
};

type GeneratePayload = {
  segment_nos?: number[];
  selected_count: number;
  skip_count?: number;
  synthesized_count?: number;
  status?: string;
  cancelled?: boolean;
  warnings?: TtsGenerationWarning[];
};

type GeneratePlanPayload = {
  start_segment_no?: number | null;
  end_segment_no?: number | null;
  target_segment_nos: number[];
  target_segment_uids: Record<number, string>;
  scoped_count?: number;
  generatable_count?: number;
  excluded_count?: number;
  new_count?: number;
  regen_count?: number;
  skip_count?: number;
  synthesize_count?: number;
  target_count?: number;
};

type GenerateSelectedOptions = {
  useRandomSeed?: boolean;
  segmentNo: number;
  segmentUid: string | null;
};

type DocumentV2BootstrapPayload = {
  segments?: {
    count?: number;
  };
  reader_document?: {
    section_count?: number;
  };
};

type DocumentV2RebuildPreviewPayload = {
  current?: {
    count?: number;
  };
  next?: {
    count?: number;
  };
  diff?: {
    count_delta?: number;
    kept_uid_count?: number;
    added_uid_count?: number;
    removed_uid_count?: number;
    renumbered_uid_count?: number;
  };
  segmentation?: {
    current?: {
      status?: string;
      current?: {
        version?: string;
        hash?: string;
      };
      stored?: {
        version?: string;
        hash?: string;
      } | null;
      generated_at?: string;
      segment_count?: number;
      mismatches?: string[];
      reason?: string;
    };
    next?: {
      segmentation_ruleset?: {
        version?: string;
        hash?: string;
      };
      segment_count?: number;
      generated_at?: string;
    };
  };
};

type UseViewerSegmentsOptions = {
  bookId: Ref<string>;
  ttsStatusEnabled: Ref<boolean>;
  segmentStatusEnabled: Ref<boolean>;
  ttsSettings: Ref<TtsAppSettings>;
  onSegmentsChanged: () => void;
  onSelectionChanged: () => void;
  onGenerated?: () => void;
  onDocumentV2Bootstrapped?: () => void | Promise<void>;
};

export function useViewerSegments(options: UseViewerSegmentsOptions) {
  const confirmStore = useConfirmStore();
  const toastStore = useToastStore();
  // The status index is replaced as a whole and can contain thousands of
  // immutable records. Avoid recursively proxying every field on load.
  const statusIndexSegments = shallowRef<TtsSegmentViewItem[]>([]);
  // Derived from the same index snapshot, so chapter and audio counters never lag the segment list.
  const chapterRanges = shallowRef<ChapterSegmentRange[]>([]);
  const audioSummary = shallowRef<GeneratedAudioSummary | null>(null);
  const statusIndexError = ref("");
  const loadingStatusIndex = ref(false);
  const loadingSelectedSegmentDetail = ref(false);
  const selectedSegmentNo = ref<number | null>(null);
  const generatingSelectedTtsSegment = ref(false);
  const generatingBatchTts = ref(false);
  const loadingTtsJobManifest = ref(false);
  const lastTtsJobManifest = ref<TtsJobManifestSummary | null>(null);
  const documentV2Busy = ref(false);
  const selectedSegmentDetailCache = ref<Record<number, TtsSegmentViewItem>>({});
  let statusIndexLoadPromise: Promise<void> | null = null;
  let statusIndexLoadKey = "";
  let statusIndexLoadedKey = "";
  const segmentDataEnabled = computed(() => {
    return Boolean(options.bookId.value);
  });

  function getSegmentNo(item: Pick<TtsSegmentViewItem, "segment_no"> | null | undefined) {
    return normalizeViewerSegmentNo(item?.segment_no);
  }

  function eventSegmentNo(event: { segment_no?: number }) {
    return normalizeViewerSegmentNo(event.segment_no);
  }

  const segmentIndexByNo = computed(() => {
    const merged = new Map<number, TtsSegmentViewItem>();
    for (const item of statusIndexSegments.value) {
      const segmentNo = getSegmentNo(item);
      if (segmentNo !== null) {
        merged.set(segmentNo, item);
      }
    }
    return merged;
  });

  function resolveSegment(segmentNo: number | null | undefined) {
    if (!Number.isFinite(Number(segmentNo))) return null;
    return segmentIndexByNo.value.get(Number(segmentNo)) ?? null;
  }

  const selectedTtsSegment = computed(() => {
    if (selectedSegmentNo.value === null) return null;
    const segmentNo = selectedSegmentNo.value;
    const summary = resolveSegment(segmentNo);
    const detail = selectedSegmentDetailCache.value[segmentNo];
    if (summary && detail) {
      return { ...detail, ...summary };
    }
    return detail ?? summary;
  });

  const activeReaderSegments = computed(() => {
    return segmentDataEnabled.value
      ? statusIndexSegments.value
      : [];
  });

  function clearSelectedSegmentDetail(segmentNo: number | null | undefined) {
    const normalizedSegmentNo = Number(segmentNo);
    if (!Number.isFinite(normalizedSegmentNo)) return;
    if (!(normalizedSegmentNo in selectedSegmentDetailCache.value)) return;
    const nextCache = { ...selectedSegmentDetailCache.value };
    delete nextCache[normalizedSegmentNo];
    selectedSegmentDetailCache.value = nextCache;
  }

  function buildGenerationSettingsQuery() {
    return buildTtsGenerationStatusQuery(options.ttsSettings.value);
  }

  function resolveSeedBase(useRandomSeed?: boolean) {
    if (useRandomSeed) {
      return Math.floor(Math.random() * 2_147_483_647);
    }
    return options.ttsSettings.value.seedBase;
  }

  async function loadStatusIndexSegments(selectedDetailSegmentNo?: number) {
    if (!options.bookId.value) {
      statusIndexSegments.value = [];
      return;
    }
    const selectedDetailQuery = selectedDetailSegmentNo !== undefined
      ? `&selected_segment_no=${encodeURIComponent(String(selectedDetailSegmentNo))}`
      : "";
    const query = `${buildGenerationSettingsQuery()}${selectedDetailQuery}`;
    const loadKey = `${options.bookId.value}?${query}`;
    if (statusIndexLoadPromise && statusIndexLoadKey === loadKey) {
      return statusIndexLoadPromise;
    }
    loadingStatusIndex.value = true;
    statusIndexLoadKey = loadKey;
    const requestPromise = (async () => {
      const payload = await fetchJson<{
        items: TtsSegmentViewItem[];
        chapter_ranges: ChapterSegmentRange[];
        audio_summary: GeneratedAudioSummary;
        selected_item?: TtsSegmentViewItem;
      }>(
        `/books/${encodeURIComponent(options.bookId.value)}/segments/status-index?${query}`,
        undefined,
        t("segments.couldNotLoadSegmentStatus"),
      );
      if (statusIndexLoadKey !== loadKey) {
        // Superseded by a newer query (e.g. settings changed mid-flight);
        // discard this stale response instead of overwriting fresher data.
        return;
      }
      statusIndexSegments.value = payload.items;
      chapterRanges.value = payload.chapter_ranges;
      audioSummary.value = payload.audio_summary;
      statusIndexError.value = "";
      statusIndexLoadedKey = loadKey;
      if (selectedDetailSegmentNo !== undefined) {
        selectedSegmentDetailCache.value = {
          ...selectedSegmentDetailCache.value,
          [selectedDetailSegmentNo]: payload.selected_item!,
        };
      }
      options.onSegmentsChanged();
      options.onSelectionChanged();
    })();
    statusIndexLoadPromise = requestPromise;
    try {
      await requestPromise;
    } catch (error) {
      console.error(error);
      if (statusIndexLoadKey === loadKey) {
        statusIndexSegments.value = [];
        chapterRanges.value = [];
        audioSummary.value = null;
        statusIndexError.value = error instanceof Error ? error.message : t("segments.couldNotLoadSegmentStatus");
        statusIndexLoadedKey = "";
        options.onSegmentsChanged();
        options.onSelectionChanged();
      }
    } finally {
      if (statusIndexLoadPromise === requestPromise && statusIndexLoadKey === loadKey) {
        statusIndexLoadPromise = null;
        statusIndexLoadKey = "";
        loadingStatusIndex.value = false;
      }
    }
  }

  function ensureStatusIndexSegments() {
    if (!options.bookId.value) return;
    const loadKey = `${options.bookId.value}?${buildGenerationSettingsQuery()}`;
    // Skip when data for this exact query is already loaded or already loading.
    if (statusIndexLoadedKey === loadKey) return;
    if (statusIndexLoadPromise && statusIndexLoadKey === loadKey) return;
    void loadStatusIndexSegments();
  }

  async function loadSelectedSegmentDetail(segmentNo: number | null | undefined) {
    const normalizedSegmentNo = Number(segmentNo);
    if (!options.bookId.value || !Number.isFinite(normalizedSegmentNo)) return;
    if (selectedSegmentDetailCache.value[normalizedSegmentNo]) return;

    loadingSelectedSegmentDetail.value = true;
    try {
      const query = buildGenerationSettingsQuery();
      const payload = await fetchJson<{ item?: TtsSegmentViewItem | null }>(
        `/books/${encodeURIComponent(options.bookId.value)}/segments/${encodeURIComponent(String(normalizedSegmentNo))}?${query}`,
        undefined,
        t("segments.couldNotLoadSegmentInfo"),
      );
      if (payload.item) {
        selectedSegmentDetailCache.value = {
          ...selectedSegmentDetailCache.value,
          [normalizedSegmentNo]: payload.item,
        };
      }
      options.onSelectionChanged();
    } catch (error) {
      console.error(error);
    } finally {
      loadingSelectedSegmentDetail.value = false;
    }
  }

  async function loadTtsJobManifest(jobId: string | null | undefined) {
    const normalizedJobId = String(jobId ?? "").trim();
    const bookId = options.bookId.value;
    if (!bookId || !normalizedJobId) return null;

    loadingTtsJobManifest.value = true;
    try {
      const payload = await fetchJson<TtsJobManifestSummary>(
        `/books/${encodeURIComponent(bookId)}/generate/jobs/${encodeURIComponent(normalizedJobId)}`,
        undefined,
        t("generation.jobLoad"),
      );
      if (bookId !== options.bookId.value) return null;
      lastTtsJobManifest.value = payload;
      return payload;
    } catch (error) {
      console.error(error);
      return null;
    } finally {
      loadingTtsJobManifest.value = false;
    }
  }

  async function refreshStatusIndexAndSelectedDetail(segmentNo: number | null | undefined) {
    if (segmentNo !== null && segmentNo !== undefined) {
      clearSelectedSegmentDetail(segmentNo);
    }
    await loadStatusIndexSegments(segmentNo ?? undefined);
  }

  async function refreshGeneration(bookId: string, segmentNo: number | null, jobId: string) {
    if (bookId !== options.bookId.value) return;
    await Promise.all([refreshStatusIndexAndSelectedDetail(segmentNo), loadTtsJobManifest(jobId)]);
    if (bookId === options.bookId.value) options.onGenerated?.();
  }

  function showSelectedDurationWarning(segmentNo: number, warnings: TtsGenerationWarning[]) {
    const warning = warnings.find((item) => item.type === "segment_duration_exceeded");
    if (!warning) return;
    const seconds = typeof warning.duration_ms === "number" ? (warning.duration_ms / 1000).toFixed(1) : null;
    toastStore.pushToast({
      type: "warning",
      message: seconds
        ? t("segments.durationExceeded", segmentNo, seconds)
        : t("segments.tooLong", segmentNo),
      durationMs: 4200,
    });
  }

  function showBatchDurationWarning(warnings: TtsGenerationWarning[]) {
    const exceededCount = warnings.filter((item) => item.type === "segment_duration_exceeded").length;
    if (exceededCount <= 0) return;
    toastStore.pushToast({
      type: "warning",
      message: t("segments.tooLongCount", exceededCount),
      durationMs: 4200,
    });
  }

  async function rulesSaved(bookId: string) {
    const saved = await waitForTtsRulesSave(bookId);
    if (options.bookId.value !== bookId) return false;
    if (!saved) toastStore.pushToast({ type: "error", message: t("segments.saveReadingRulesAndRetry") });
    return saved;
  }

  async function generateSelectedTtsSegment(input: GenerateSelectedOptions) {
    const bookId = options.bookId.value;
    const { segmentNo: targetSegmentNo, segmentUid } = input;
    if (!bookId || generatingSelectedTtsSegment.value) return;
    if (!segmentUid) {
      toastStore.pushToast({ type: "error", message: t("segments.sentenceUIDUnavailableReloadText") });
      return;
    }

    if (!await rulesSaved(bookId)) return;
    generatingSelectedTtsSegment.value = true;
    const seedBase = resolveSeedBase(input.useRandomSeed);
    let backendJobId = "";
    try {
      const streamJob = await runTtsStreamJob<GeneratePayload>({
        endpoint: `/books/${encodeURIComponent(bookId)}/generate/stream`,
        title: t("segments.generateSelectedSegment"),
        initialDetail: t("segments.preparingSegment", targetSegmentNo),
        total: 1,
        errorMessage: t("segments.selectedSegmentFailed"),
        progressDetail: (event) => {
          const segmentNo = eventSegmentNo(event);
          return Number.isFinite(segmentNo) ? t("segments.synthesizingSegment", segmentNo) : t("segments.synthesizingAudio");
        },
        onJob: (job) => {
          backendJobId = String(job.jobId ?? "").trim();
        },
        request: {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            segment_nos: [targetSegmentNo],
            segment_uids: { [targetSegmentNo]: segmentUid },
            ...buildTtsProjectGenerationRequestSettings(options.ttsSettings.value, { seedBase }),
          }),
        },
      });

      const payload = streamJob.result;
      showSelectedDurationWarning(targetSegmentNo, payload.warnings ?? []);
      if (payload.cancelled) streamJob.cancel(payload.selected_count);
      else streamJob.finish(t("segments.segmentGenerated", targetSegmentNo));
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? t("segments.ttsFailedReason", error.message) : t("segments.ttsFailed"),
        durationMs: 4600,
      });
    } finally {
      await refreshGeneration(bookId, targetSegmentNo, backendJobId);
      generatingSelectedTtsSegment.value = false;
    }
  }

  async function generateTtsRange(input: {
    startSegmentNo: number | null;
    endSegmentNo: number | null;
    chapterUid?: string | null;
    includeUnprocessed: boolean;
    includeNeedsRegen: boolean;
    includeVoiceChanged: boolean;
    includeTtsChanged: boolean;
    includeCharacterChanged: boolean;
    includeGenerationSettingsChanged: boolean;
    numSteps?: number;
  }) {
    const bookId = options.bookId.value;
    if (!bookId || generatingBatchTts.value) return;

    if (!await rulesSaved(bookId)) return;
    const numSteps = Math.max(1, Math.round(Number(input.numSteps) || options.ttsSettings.value.numSteps));
    const generationSettings = { ...options.ttsSettings.value, numSteps };
    let plan: GeneratePlanPayload;
    try {
      plan = await fetchJson<GeneratePlanPayload>(
        `/books/${encodeURIComponent(bookId)}/generate/plan`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            start_segment_no: input.startSegmentNo,
            end_segment_no: input.endSegmentNo,
            chapter_uid: input.chapterUid || null,
            include_unprocessed: Boolean(input.includeUnprocessed),
            include_needs_regen: Boolean(input.includeNeedsRegen),
            include_voice_changed: Boolean(input.includeVoiceChanged),
            include_tts_changed: Boolean(input.includeTtsChanged),
            include_character_changed: Boolean(input.includeCharacterChanged),
            include_generation_settings_changed: Boolean(input.includeGenerationSettingsChanged),
            ...buildTtsGenerationPlanSettings(generationSettings),
          }),
        },
        t("segments.planningFailed"),
      );
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? t("segments.planningFailedReason", error.message) : t("segments.planningFailed"),
        durationMs: 4200,
      });
      return;
    }

    if (options.bookId.value !== bookId) return;
    const targetSegmentNos = plan.target_segment_nos;
    if (targetSegmentNos.length === 0) {
      toastStore.pushToast({
        type: "warning",
        message: t("segments.noSegmentsToGenerate"),
        durationMs: 3200,
      });
      return;
    }

    const confirmed = await confirmStore.openConfirm({
      title: t("segments.confirmGeneration"),
      message: t("segments.generateAudioWithSelectedOptions"),
      details: [
        t("batchGenerateSection.generationSummary", getTtsModel(generationSettings.checkpoint).label, numSteps, generationSettings.seedBase),
        t("segments.sentenceRange", plan.start_segment_no ?? "-", plan.end_segment_no ?? "-", Number(plan.scoped_count ?? 0)),
        t("segments.generationCounts", Number(plan.new_count ?? 0), Number(plan.regen_count ?? 0)),
        t("segments.synthesizeSilentSkip", Number(plan.synthesize_count ?? 0), Number(plan.skip_count ?? 0)),
        t("segments.unavailableCount", Number(plan.excluded_count ?? 0)),
        t("segments.totalToProcess", Number(plan.target_count ?? targetSegmentNos.length)),
      ],
      confirmText: t("segments.generate"),
      cancelText: t("libraryBookNotes.cancel"),
      tone: "warning",
    });
    if (!confirmed || options.bookId.value !== bookId) {
      return;
    }

    generatingBatchTts.value = true;
    let backendJobId = "";
    try {
      const streamJob = await runTtsStreamJob<GeneratePayload>({
        endpoint: `/books/${encodeURIComponent(bookId)}/generate/stream`,
        title: t("segments.generateProjectAudio"),
        initialDetail: t("segments.preparingGeneration"),
        total: targetSegmentNos.length,
        errorMessage: t("segments.projectGenerationFailed"),
        progressDetail: (event) => {
          const segmentNo = eventSegmentNo(event);
          return Number.isFinite(segmentNo) ? t("segments.synthesizingSegment", segmentNo) : t("segments.synthesizingAudio");
        },
        onJob: (job) => {
          backendJobId = String(job.jobId ?? "").trim();
        },
        request: {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            segment_nos: targetSegmentNos,
            segment_uids: plan.target_segment_uids,
            ...buildTtsProjectGenerationRequestSettings(generationSettings),
          }),
        },
      });

      const payload = streamJob.result;
      showBatchDurationWarning(payload.warnings ?? []);
      if (payload.cancelled) streamJob.cancel(payload.selected_count);
      else streamJob.finish(t("segments.segmentsGenerated", payload.synthesized_count));
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? t("segments.batchFailedReason", error.message) : t("segments.batchFailed"),
        durationMs: 4600,
      });
    } finally {
      await refreshGeneration(bookId, selectedSegmentNo.value, backendJobId);
      generatingBatchTts.value = false;
    }
  }

  async function bootstrapDocumentV2() {
    if (!options.bookId.value) return null;
    const streamJob = await runTtsStreamJob<DocumentV2BootstrapPayload>({
      endpoint: `/books/${encodeURIComponent(options.bookId.value)}/document-v2/bootstrap/stream`,
      request: { method: "POST" },
      title: t("segments.rebuildSegments"),
      initialDetail: t("segments.checkingDocumentStructure"),
      total: 100,
      emptyBodyMessage: t("segments.emptyRebuildResponse"),
      errorPrefix: t("segments.v2RebuildFailed"),
      errorMessage: t("segments.rebuildFailed"),
      completeDetail: t("segments.applyingRebuild"),
      progressDetail: () => t("segments.rebuildingSegments"),
    });
    const payload = streamJob.result;
    if (!payload) {
      streamJob.fail(t("segments.noRebuildResult"));
      throw new Error(t("segments.noRebuildResult"));
    }
    try {
      await refreshStatusIndexAndSelectedDetail(selectedSegmentNo.value);
      streamJob.finish(t("segments.rebuiltCount", payload.segments?.count ?? 0));
    } catch (error) {
      streamJob.fail(t("segments.couldNotApplyRebuild"));
      throw error;
    }
    return payload;
  }
  async function loadDocumentV2RebuildPreview() {
    if (!options.bookId.value) return null;
    return fetchJson<DocumentV2RebuildPreviewPayload>(
      `/books/${encodeURIComponent(options.bookId.value)}/document-v2/rebuild-preview`,
      undefined,
      t("library.couldNotLoadRebuildPreview"),
    );
  }

  function formatCountDelta(value: number) {
    if (value === 0) return "0";
    return value > 0 ? `+${value}` : String(value);
  }

  function formatSegmentationStatus(status: string | undefined) {
    if (status === "current") return t("libraryMetadataDialog.upToDate");
    if (status === "stale") return t("libraryMetadataDialog.outdated");
    if (status === "unknown") return t("libraryMetadataDialog.unknown");
    return status || "-";
  }

  function buildDocumentV2PreviewDetails(payload: DocumentV2RebuildPreviewPayload | null) {
    if (!payload) {
      return [t("segments.previewUnavailableRebuildWillUseCurrent")];
    }

    const diff = payload.diff ?? {};
    const segmentation = payload.segmentation;
    const details = [
      t("segments.currentSegments", Number(payload.current?.count ?? 0)),
      t("segments.afterRebuild", Number(payload.next?.count ?? 0), formatCountDelta(Number(diff.count_delta ?? 0))),
      t("segments.ruleStatus", formatSegmentationStatus(segmentation?.current?.status)),
      t("segments.savedRules", segmentation?.current?.stored?.version ?? "-"),
      t("segments.newRules", segmentation?.next?.segmentation_ruleset?.version ?? segmentation?.current?.current?.version ?? "-"),
      t("segments.uidsKept", Number(diff.kept_uid_count ?? 0)),
      t("segments.uidsAddedRemoved", Number(diff.added_uid_count ?? 0), Number(diff.removed_uid_count ?? 0)),
      t("segments.renumberedUIDs", Number(diff.renumbered_uid_count ?? 0)),
    ];

    return details;
  }

  async function bootstrapDocumentV2Project() {
    if (!options.bookId.value || documentV2Busy.value) return;
    documentV2Busy.value = true;
    try {
      const preview = await loadDocumentV2RebuildPreview();
      const confirmed = await confirmStore.openConfirm({
        title: t("segments.rebuildSegmentStructure"),
        message: t("segments.comparisonBeforeAndAfterRebuild"),
        details: buildDocumentV2PreviewDetails(preview),
        confirmText: t("project.rebuild"),
        cancelText: t("libraryBookNotes.cancel"),
        tone: "warning",
      });
      if (!confirmed) {
        return;
      }

      const payload = await bootstrapDocumentV2();
      await options.onDocumentV2Bootstrapped?.();
      toastStore.pushToast({
        type: "success",
        message: t("segments.v2RebuiltSegments", payload?.segments?.count ?? 0),
        durationMs: 3600,
      });
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: t("segments.v2RebuildFailed"),
        durationMs: 3200,
      });
    } finally {
      documentV2Busy.value = false;
    }
  }

  watch(
    () => options.bookId.value,
    () => {
      statusIndexSegments.value = [];
      chapterRanges.value = [];
      audioSummary.value = null;
      statusIndexError.value = "";
      statusIndexLoadedKey = "";
      selectedSegmentDetailCache.value = {};
      selectedSegmentNo.value = null;
      lastTtsJobManifest.value = null;
      options.onSegmentsChanged();
      options.onSelectionChanged();
      if (segmentDataEnabled.value && options.bookId.value) {
        ensureStatusIndexSegments();
      }
    },
    { immediate: true },
  );

  watch(selectedSegmentNo, (segmentNo) => {
    if (segmentNo !== null && options.ttsStatusEnabled.value) {
      void loadSelectedSegmentDetail(segmentNo);
    }
    options.onSelectionChanged();
  });

  watch(segmentDataEnabled, (enabled) => {
    if (!enabled) {
      selectedSegmentNo.value = null;
      statusIndexSegments.value = [];
      statusIndexLoadedKey = "";
    }
    if (enabled && statusIndexSegments.value.length === 0) {
      ensureStatusIndexSegments();
    }
    options.onSegmentsChanged();
    options.onSelectionChanged();
  }, { immediate: true });

  watch(options.ttsStatusEnabled, (enabled) => {
    if (!enabled) {
      selectedSegmentNo.value = null;
    }
    if (enabled && selectedSegmentNo.value !== null) {
      void loadSelectedSegmentDetail(selectedSegmentNo.value);
    }
  });

  watch(
    () => buildGenerationSettingsQuery(),
    () => {
      selectedSegmentDetailCache.value = {};
      if (segmentDataEnabled.value && options.bookId.value) {
        // Shares the key-based dedupe with the other watchers: an identical
        // query never refetches, a changed query supersedes the in-flight load.
        ensureStatusIndexSegments();
      }
    },
  );

  return {
    activeReaderSegments,
    audioSummary,
    chapterRanges,
    statusIndexError,
    generatingBatchTts,
    generatingSelectedTtsSegment,
    lastTtsJobManifest,
    loadingTtsJobManifest,
    loadingStatusIndex,
    loadingSelectedSegmentDetail,
    selectedSegmentNo,
    selectedSegmentDetailCache,
    selectedTtsSegment,
    segmentIndexByNo,
    documentV2Busy,
    statusIndexSegments,
    generateSelectedTtsSegment,
    generateTtsRange,
    bootstrapDocumentV2Project,
    clearSelectedSegmentDetail,
    loadSelectedSegmentDetail,
    loadStatusIndexSegments,
    refreshStatusIndexAndSelectedDetail,
    resolveSegment,
  };
}
