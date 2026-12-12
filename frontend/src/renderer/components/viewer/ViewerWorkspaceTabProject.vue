<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { RefreshCw, Wrench } from "lucide-vue-next";
import { fetchJson, type GeneratedAudioSummary } from "../../lib/api";
import type { ViewerBook } from "../../types/viewer";

const props = defineProps<{
  bookId: string;
  book?: ViewerBook | null;
  documentV2Busy?: boolean;
  // Served with the viewer's status index; no separate full-book scan.
  audioSummary: GeneratedAudioSummary | null;
  loadingAudioSummary: boolean;
  audioSummaryError: string;
}>();

const emit = defineEmits<{
  "bootstrap-document-v2": [];
  "metadata-regenerated": [];
}>();

type SegmentationStatusPayload = {
  status?: "current" | "stale" | "unknown" | string;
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

type DocumentV2StatusPayload = {
  segmentation?: SegmentationStatusPayload;
};

type MetadataRegenerateResponse = {
  book?: ViewerBook;
  metadata?: ViewerBook["metadata"];
  lookup?: {
    auto_applied?: boolean;
  };
};

const segmentationStatus = ref<SegmentationStatusPayload | null>(null);
const segmentationStatusLoading = ref(false);
const metadataBusy = ref(false);
const metadataMessage = ref("");
const bookLoading = ref(false);
const currentBook = ref<ViewerBook | null>(null);
const metadataResult = ref<MetadataRegenerateResponse["metadata"] | null>(null);
const audioSummary = computed(() => props.audioSummary);
const audioSummaryLoading = computed(() => props.loadingAudioSummary);
const audioSummaryError = computed(() => props.audioSummaryError);
const displayedBook = computed(() => currentBook.value ?? props.book ?? null);
const displayedMetadata = computed(() => metadataResult.value ?? displayedBook.value?.metadata ?? null);
const displayedTitle = computed(() =>
  displayedMetadata.value?.title
  ?? displayedMetadata.value?.metadata_lookup?.selected?.title
  ?? displayedBook.value?.title
  ?? props.book?.title
  ?? props.bookId,
);
const externalIds = computed(() =>
  Object.entries(displayedMetadata.value?.external_ids ?? {}).filter(([, value]) => Boolean(value)),
);

const segmentationStatusLabel = computed(() => {
  const status = segmentationStatus.value?.status;
  if (status === "current") return "최신";
  if (status === "stale") return "구버전";
  if (status === "unknown") return "미확인";
  return status || "-";
});

const segmentationStatusClass = computed(() => {
  if (segmentationStatus.value?.status === "current") return "text-success";
  if (segmentationStatus.value?.status === "stale") return "text-warning";
  return "text-soft-foreground";
});

function formatMetadataValue(value: string | number | boolean | null | undefined) {
  if (value === null || value === undefined || value === "") return "";
  // Providers return publication dates as midnight timestamps; the day is what matters.
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}T/.test(value)) return new Date(value).toLocaleDateString("sv-SE");
  return String(value);
}

const metadataRows = computed(() => {
  const metadata = displayedMetadata.value;
  return [
    ["저자", formatMetadataValue(metadata?.author)],
    ["출판사", formatMetadataValue(metadata?.publisher)],
    ["출간일", formatMetadataValue(metadata?.published)],
    ["시리즈", formatMetadataValue(metadata?.series ?? metadata?.label)],
    ["권차", formatMetadataValue(metadata?.volume)],
    ["ISBN", formatMetadataValue(metadata?.isbn)],
    ["언어", formatMetadataValue(metadata?.language)],
    ["분량", formatMetadataValue(metadata?.extent)],
    ["본문", formatCharacterCount(metadata?.character_count)],
    ...externalIds.value.map(([key, value]) => [key, String(value)]),
  ].filter(([, value]) => value && value !== "-");
});

function formatCharacterCount(value: number | null | undefined) {
  return value ? `${value.toLocaleString()}자` : "-";
}

function formatAudioDuration(value: number | null | undefined) {
  const durationMs = Number(value);
  if (!Number.isFinite(durationMs) || durationMs < 0) return "-";

  const totalSeconds = Math.round(durationMs / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return `${hours}시간 ${minutes}분 ${seconds}초`;
  if (minutes > 0) return `${minutes}분 ${seconds}초`;
  return `${seconds}초`;
}

const generatedAudioSummaryLabel = computed(() => {
  if (audioSummaryLoading.value) return "불러오는 중";
  if (audioSummaryError.value) return "확인 실패";
  const count = Math.max(0, Number(audioSummary.value?.generated_audio_count ?? 0));
  return `${formatAudioDuration(audioSummary.value?.total_duration_ms ?? 0)} · ${count.toLocaleString()}개`;
});

async function loadSegmentationStatus() {
  if (!props.bookId) {
    segmentationStatus.value = null;
    return;
  }
  segmentationStatusLoading.value = true;
  const bookId = props.bookId;
  try {
    const payload = await fetchJson<DocumentV2StatusPayload>(
      `/books/${encodeURIComponent(bookId)}/document-v2/status`,
      undefined,
      "세그먼트 규칙 상태를 불러오지 못했습니다.",
    );
    if (props.bookId === bookId) {
      segmentationStatus.value = payload.segmentation ?? null;
    }
  } catch (error) {
    console.error(error);
    if (props.bookId === bookId) {
      segmentationStatus.value = null;
    }
  } finally {
    if (props.bookId === bookId) {
      segmentationStatusLoading.value = false;
    }
  }
}

async function loadBookMetadata() {
  if (!props.bookId) {
    currentBook.value = null;
    return;
  }
  bookLoading.value = true;
  const bookId = props.bookId;
  try {
    const payload = await fetchJson<ViewerBook>(
      `/books/${encodeURIComponent(bookId)}`,
      undefined,
      "프로젝트 메타정보를 불러오지 못했습니다.",
    );
    if (props.bookId === bookId) {
      currentBook.value = payload;
      metadataResult.value = null;
    }
  } catch (error) {
    console.error(error);
    if (props.bookId === bookId) {
      currentBook.value = props.book ?? null;
    }
  } finally {
    if (props.bookId === bookId) {
      bookLoading.value = false;
    }
  }
}

async function regenerateMetadata() {
  if (!props.bookId || metadataBusy.value) return;
  metadataBusy.value = true;
  metadataMessage.value = "";
  const bookId = props.bookId;
  try {
    const payload = await fetchJson<MetadataRegenerateResponse>(
      `/books/${encodeURIComponent(bookId)}/metadata/regenerate`,
      { method: "POST" },
      "메타정보 재생성에 실패했습니다.",
    );
    if (props.bookId !== bookId) return;
    currentBook.value = payload.book ?? currentBook.value;
    metadataResult.value = payload.metadata ?? null;
    metadataMessage.value = payload.lookup?.auto_applied === false
      ? "후보를 찾았지만 자동 적용 기준에는 못 미쳤습니다."
      : "메타정보를 재생성했습니다.";
    emit("metadata-regenerated");
  } catch (error) {
    console.error(error);
    if (props.bookId === bookId) {
      metadataResult.value = null;
      metadataMessage.value = error instanceof Error ? error.message : "메타정보 재생성에 실패했습니다.";
    }
  } finally {
    if (props.bookId === bookId) {
      metadataBusy.value = false;
    }
  }
}

watch(
  () => props.bookId,
  () => {
    metadataResult.value = null;
    metadataMessage.value = "";
    currentBook.value = null;
    void loadBookMetadata();
    void loadSegmentationStatus();
  },
  { immediate: true },
);

watch(
  () => props.documentV2Busy,
  (busy, wasBusy) => {
    if (wasBusy && !busy) {
      void loadSegmentationStatus();
    }
  },
);
</script>

<template>
  <div class="space-y-3">
    <section class="rounded-xl border border-border/60 bg-card/75">
      <div class="flex items-start gap-2 px-4 py-3">
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold leading-5 text-foreground">{{ bookLoading ? '불러오는 중…' : displayedTitle }}</p>
        </div>
        <button
          type="button"
          class="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
          :disabled="metadataBusy"
          title="제목·저자·ISBN 등을 다시 조회해 자동 적용 기준을 통과한 값만 반영합니다"
          @click="regenerateMetadata"
        >
          <RefreshCw :size="13" :class="metadataBusy ? 'animate-spin' : ''" />
          {{ metadataBusy ? '조회 중' : '다시 조회' }}
        </button>
      </div>
      <dl class="grid grid-cols-[4rem_minmax(0,1fr)] gap-x-3 gap-y-1.5 border-t border-border/50 px-4 py-3 text-xs">
        <template v-for="[label, value] in metadataRows" :key="label">
          <dt class="text-faint-foreground">{{ label }}</dt>
          <dd class="break-words text-foreground">{{ value }}</dd>
        </template>
        <dt class="text-faint-foreground">생성 음원</dt>
        <dd :class="audioSummaryError ? 'text-destructive' : 'text-foreground'" :title="audioSummaryError || undefined">{{ generatedAudioSummaryLabel }}</dd>
        <template v-if="displayedMetadata?.description">
          <dt class="text-faint-foreground">설명</dt>
          <dd class="break-words leading-5 text-soft-foreground">{{ displayedMetadata.description }}</dd>
        </template>
      </dl>
      <p v-if="metadataMessage" class="border-t border-border/50 px-4 py-2 text-xs" :class="metadataResult ? 'text-success' : 'text-destructive'">
        {{ metadataMessage }}<span v-if="displayedMetadata?.metadata_lookup?.rejected_count" class="text-muted-foreground"> · 제외 후보 {{ displayedMetadata.metadata_lookup.rejected_count }}개</span>
      </p>
    </section>

    <section class="flex items-center gap-2 rounded-xl border border-border/60 bg-card/75 px-4 py-3">
      <p class="flex-1 text-sm font-semibold text-foreground">세그먼트 구조</p>
      <span class="text-xs font-semibold" :class="segmentationStatusClass">{{ segmentationStatusLoading ? '확인 중' : segmentationStatusLabel }}</span>
      <button
        type="button"
        class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
        :disabled="documentV2Busy"
        title="EPUB 원문 기준으로 문서·세그먼트 구조를 다시 계산합니다"
        @click="$emit('bootstrap-document-v2')"
      >
        <Wrench :size="13" />
        {{ documentV2Busy ? '재구성 중' : '재구성' }}
      </button>
    </section>
  </div>
</template>
