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
        "세그먼트 상태를 불러오지 못했습니다.",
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
        statusIndexError.value = error instanceof Error ? error.message : "세그먼트 상태를 불러오지 못했습니다.";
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
        "세그먼트 정보를 불러오지 못했습니다.",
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
        "TTS job manifest load failed",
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
        ? `세그먼트 #${segmentNo}가 ${seconds}초로 30초 제한을 초과했습니다.`
        : `세그먼트 #${segmentNo}가 30초 제한을 초과했습니다.`,
      durationMs: 4200,
    });
  }

  function showBatchDurationWarning(warnings: TtsGenerationWarning[]) {
    const exceededCount = warnings.filter((item) => item.type === "segment_duration_exceeded").length;
    if (exceededCount <= 0) return;
    toastStore.pushToast({
      type: "warning",
      message: `${exceededCount}개 세그먼트가 30초 제한을 초과했습니다.`,
      durationMs: 4200,
    });
  }

  async function rulesSaved(bookId: string) {
    const saved = await waitForTtsRulesSave(bookId);
    if (options.bookId.value !== bookId) return false;
    if (!saved) toastStore.pushToast({ type: "error", message: "읽기 규칙을 저장한 뒤 다시 생성하세요." });
    return saved;
  }

  async function generateSelectedTtsSegment(input: GenerateSelectedOptions) {
    const bookId = options.bookId.value;
    const { segmentNo: targetSegmentNo, segmentUid } = input;
    if (!bookId || generatingSelectedTtsSegment.value) return;
    if (!segmentUid) {
      toastStore.pushToast({ type: "error", message: "문장 UID를 확인할 수 없습니다. 본문을 다시 불러오세요." });
      return;
    }

    if (!await rulesSaved(bookId)) return;
    generatingSelectedTtsSegment.value = true;
    const seedBase = resolveSeedBase(input.useRandomSeed);
    let backendJobId = "";
    try {
      const streamJob = await runTtsStreamJob<GeneratePayload>({
        endpoint: `/books/${encodeURIComponent(bookId)}/generate/stream`,
        title: "선택 세그먼트 음성 생성",
        initialDetail: `세그먼트 ${targetSegmentNo} 생성 준비 중`,
        total: 1,
        errorMessage: "선택 세그먼트 생성 실패",
        progressDetail: (event) => {
          const segmentNo = eventSegmentNo(event);
          return Number.isFinite(segmentNo) ? `세그먼트 ${segmentNo} 음성 합성 중` : "음성 합성 중";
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
      else streamJob.finish(`세그먼트 ${targetSegmentNo} 생성 완료`);
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? `TTS 생성 실패: ${error.message}` : "TTS 생성 실패",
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
        "TTS generation plan failed",
      );
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? `생성 계획 실패: ${error.message}` : "생성 계획 실패",
        durationMs: 4200,
      });
      return;
    }

    if (options.bookId.value !== bookId) return;
    const targetSegmentNos = plan.target_segment_nos;
    if (targetSegmentNos.length === 0) {
      toastStore.pushToast({
        type: "warning",
        message: "생성할 세그먼트가 없습니다.",
        durationMs: 3200,
      });
      return;
    }

    const confirmed = await confirmStore.openConfirm({
      title: "음성 생성 확인",
      message: "선택한 조건으로 음성을 생성합니다.",
      details: [
        `${getTtsModel(generationSettings.checkpoint).label} · ${numSteps}스텝 · 시드 ${generationSettings.seedBase}`,
        `범위: 문장 ${plan.start_segment_no ?? "-"}–${plan.end_segment_no ?? "-"} (${Number(plan.scoped_count ?? 0)}개)`,
        `신규 ${Number(plan.new_count ?? 0)}개 · 재생성 ${Number(plan.regen_count ?? 0)}개`,
        `음성 합성 ${Number(plan.synthesize_count ?? 0)}개 · 무음/건너뛰기 ${Number(plan.skip_count ?? 0)}개`,
        `라벨·음성 미지정 등으로 생성 불가: ${Number(plan.excluded_count ?? 0)}개`,
        `총 처리: ${Number(plan.target_count ?? targetSegmentNos.length)}개`,
      ],
      confirmText: "생성",
      cancelText: "취소",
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
        title: "프로젝트 음성 생성",
        initialDetail: "생성 준비 중",
        total: targetSegmentNos.length,
        errorMessage: "프로젝트 음성 생성 실패",
        progressDetail: (event) => {
          const segmentNo = eventSegmentNo(event);
          return Number.isFinite(segmentNo) ? `세그먼트 ${segmentNo} 음성 합성 중` : "음성 합성 중";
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
      else streamJob.finish(`음성 ${payload.synthesized_count}개 세그먼트 생성 완료`);
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? `일괄 생성 실패: ${error.message}` : "일괄 생성 실패",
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
      title: "세그먼트 재구성",
      initialDetail: "문서 구조 확인 중",
      total: 100,
      emptyBodyMessage: "세그먼트 재구성 응답이 비어 있습니다.",
      errorPrefix: "Document v2 bootstrap failed",
      errorMessage: "세그먼트 재구성 실패",
      completeDetail: "재구성 결과 반영 중",
      progressDetail: () => "세그먼트 재구성 중",
    });
    const payload = streamJob.result;
    if (!payload) {
      streamJob.fail("세그먼트 재구성 결과가 없습니다.");
      throw new Error("Document v2 bootstrap completed without result");
    }
    try {
      await refreshStatusIndexAndSelectedDetail(selectedSegmentNo.value);
      streamJob.finish(`세그먼트 ${payload.segments?.count ?? 0}개 재구성 완료`);
    } catch (error) {
      streamJob.fail("재구성 결과 반영 실패");
      throw error;
    }
    return payload;
  }
  async function loadDocumentV2RebuildPreview() {
    if (!options.bookId.value) return null;
    return fetchJson<DocumentV2RebuildPreviewPayload>(
      `/books/${encodeURIComponent(options.bookId.value)}/document-v2/rebuild-preview`,
      undefined,
      "Document v2 rebuild preview failed",
    );
  }

  function formatCountDelta(value: number) {
    if (value === 0) return "0";
    return value > 0 ? `+${value}` : String(value);
  }

  function formatSegmentationStatus(status: string | undefined) {
    if (status === "current") return "최신";
    if (status === "stale") return "구버전";
    if (status === "unknown") return "미확인";
    return status || "-";
  }

  function buildDocumentV2PreviewDetails(payload: DocumentV2RebuildPreviewPayload | null) {
    if (!payload) {
      return ["재생성 preview를 불러오지 못했습니다. 실행하면 현재 규칙으로 세그먼트를 다시 구성합니다."];
    }

    const diff = payload.diff ?? {};
    const segmentation = payload.segmentation;
    const details = [
      `현재 세그먼트: ${Number(payload.current?.count ?? 0)}개`,
      `재생성 후: ${Number(payload.next?.count ?? 0)}개 (${formatCountDelta(Number(diff.count_delta ?? 0))})`,
      `분할 규칙 상태: ${formatSegmentationStatus(segmentation?.current?.status)}`,
      `저장 규칙: ${segmentation?.current?.stored?.version ?? "-"}`,
      `적용할 규칙: ${segmentation?.next?.segmentation_ruleset?.version ?? segmentation?.current?.current?.version ?? "-"}`,
      `유지되는 UID: ${Number(diff.kept_uid_count ?? 0)}개`,
      `추가 UID: ${Number(diff.added_uid_count ?? 0)}개 / 제거 UID: ${Number(diff.removed_uid_count ?? 0)}개`,
      `번호 변경 UID: ${Number(diff.renumbered_uid_count ?? 0)}개`,
    ];

    return details;
  }

  async function bootstrapDocumentV2Project() {
    if (!options.bookId.value || documentV2Busy.value) return;
    documentV2Busy.value = true;
    try {
      const preview = await loadDocumentV2RebuildPreview();
      const confirmed = await confirmStore.openConfirm({
        title: "세그먼트 구조를 재생성할까요?",
        message: "현재 세그먼트 구성과 재생성 후 구성을 비교했습니다.",
        details: buildDocumentV2PreviewDetails(preview),
        confirmText: "재구성",
        cancelText: "취소",
        tone: "warning",
      });
      if (!confirmed) {
        return;
      }

      const payload = await bootstrapDocumentV2();
      await options.onDocumentV2Bootstrapped?.();
      toastStore.pushToast({
        type: "success",
        message: `v2 재구성 완료. 세그먼트 ${payload?.segments?.count ?? 0}개`,
        durationMs: 3600,
      });
    } catch (error) {
      console.error(error);
      toastStore.pushToast({
        type: "error",
        message: "v2 문서 재구성 실패",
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
