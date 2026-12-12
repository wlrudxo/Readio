<script lang="ts">
export type SegmentationStatusPayload = {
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
</script>

<script setup lang="ts">
import type { LibraryBookItem as BookItem } from "../../store/libraryStore";
import LibraryBookNotes from "./LibraryBookNotes.vue";

const props = defineProps<{
  book: BookItem;
  title: string;
  voicePercent: number;
  segmentation: SegmentationStatusPayload | null;
  loading: boolean;
}>();
const emit = defineEmits<{ close: [] }>();

function formatMetadataValue(value: string | number | boolean | null | undefined) {
  if (value === null || value === undefined || value === "") return "-";
  return String(value);
}

function metadataExternalIds(book: BookItem | null) {
  return Object.entries(book?.metadata?.external_ids ?? {}).filter(([, value]) => Boolean(value));
}

function formatCharacterCount(book: BookItem) {
  const characterCount = book.source_kind === "package" ? book.library?.character_count : book.metadata?.character_count ?? book.library?.character_count;
  if (characterCount) {
    return `${characterCount.toLocaleString()}자`;
  }

  return "-";
}

function formatVoiceGenerationProgress(book: BookItem) {
  if (book.can_produce && !book.studio_progress) return book.progress_error ? "조회 실패" : "계산 중";
  const percent = props.voicePercent;
  const generated = book.studio_progress?.generated_count ?? Number(book.library?.voice_generated_count ?? 0);
  const total = book.studio_progress?.segment_count ?? Number(book.library?.voice_total_count ?? 0);
  if (total <= 0) {
    return "0%";
  }
  return `${Number(percent.toFixed(1))}% (${generated}/${total})`;
}

function formatChapterCount(book: BookItem) {
  return book.library?.chapter_count ? `${book.library.chapter_count}개` : "-";
}

function formatBooleanStatus(value: unknown) {
  if (value === undefined && props.book.can_produce) return props.book.progress_error ? "조회 실패" : "확인 중";
  return value ? "준비됨" : "없음";
}

function formatSegmentationStatus(status: string | undefined) {
  if (status === "current") return "최신";
  if (status === "stale") return "구버전";
  if (status === "unknown") return "미확인";
  return status || "-";
}

function formatSegmentationGeneratedAt(value: string | undefined) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}
</script>

<template>
  <div
    class="fixed inset-0 z-40 flex items-center justify-center bg-black/45 px-4"
    @click.self="emit('close')"
  >
    <div class="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-xl bg-card px-5 pb-5 shadow-2xl">
      <div class="sticky top-0 z-10 flex items-start justify-between gap-4 bg-card pt-5 pb-2">
        <div>
          <p class="text-xs font-semibold uppercase tracking-[0.2em] text-faint-foreground">Metadata</p>
          <h3 class="mt-1 text-lg font-semibold text-foreground">
            {{ title }}
          </h3>
        </div>
        <button
          class="rounded-md px-2 py-1 text-sm text-faint-foreground transition-colors hover:bg-muted hover:text-soft-foreground"
          @click="emit('close')"
        >
          닫기
        </button>
      </div>

      <div class="mt-4 grid gap-2 rounded-lg bg-muted/60 px-3 py-3 text-xs text-soft-foreground">
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">제목</p>
          <p class="min-w-0 break-words text-foreground">{{ title }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">저자</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.author) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">ISBN</p>
          <p class="min-w-0 break-all font-mono">{{ formatMetadataValue(book.metadata?.isbn) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">출판사</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.publisher) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">출간일</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.published) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">언어</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.language) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">시리즈</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.series ?? book.metadata?.label) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">권차</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.volume) }}</p>
        </div>
        <div
          v-if="book.metadata?.extent"
          class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2"
        >
          <p class="font-semibold text-muted-foreground">분량</p>
          <p class="min-w-0 break-words">{{ book.metadata.extent }}</p>
        </div>
        <div
          v-if="metadataExternalIds(book).length > 0"
          class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2"
        >
          <p class="font-semibold text-muted-foreground">외부 ID</p>
          <div class="min-w-0 space-y-1">
            <p
              v-for="[key, value] in metadataExternalIds(book)"
              :key="key"
              class="break-all font-mono"
            >
              {{ key }}: {{ value }}
            </p>
          </div>
        </div>
        <div
          v-if="book.metadata?.description"
          class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2"
        >
          <p class="font-semibold text-muted-foreground">설명</p>
          <p class="min-w-0 break-words leading-5">{{ book.metadata.description }}</p>
        </div>
      </div>

      <LibraryBookNotes :key="book.id" :book-id="book.id" :editable="book.can_produce" />

      <div class="mt-4 grid grid-cols-2 gap-3 text-sm">
        <div class="rounded-lg bg-muted/60 px-3 py-2">
          <p class="text-[11px] uppercase tracking-[0.14em] text-faint-foreground">음성 생성률</p>
          <p class="mt-1 text-foreground">{{ formatVoiceGenerationProgress(book) }}</p>
        </div>
        <div class="rounded-lg bg-muted/60 px-3 py-2">
          <p class="text-[11px] uppercase tracking-[0.14em] text-faint-foreground">글자 수</p>
          <p class="mt-1 text-foreground">{{ formatCharacterCount(book) }}</p>
        </div>
        <div class="rounded-lg bg-muted/60 px-3 py-2">
          <p class="text-[11px] uppercase tracking-[0.14em] text-faint-foreground">챕터 수</p>
          <p class="mt-1 text-foreground">{{ formatChapterCount(book) }}</p>
        </div>
      </div>

      <div class="mt-4 grid grid-cols-2 gap-2 text-xs">
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">원본 EPUB</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.has_epub) }}</p>
        </div>
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">세그먼트</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.segments_v2_ready) }}</p>
        </div>
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">화자 라벨</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.speaker_labels_ready) }}</p>
        </div>
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">Timeline</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.timeline_ready) }}</p>
        </div>
      </div>

      <div v-if="book.can_produce" class="mt-4 rounded-lg border border-border/60 px-3 py-2 text-xs">
        <div class="flex items-center justify-between gap-3">
          <p class="text-faint-foreground">세그먼트 분할 규칙</p>
          <p
            class="font-semibold"
            :class="segmentation?.status === 'current' ? 'text-success' : segmentation?.status === 'stale' ? 'text-warning' : 'text-soft-foreground'"
          >
            {{ loading ? '확인 중' : formatSegmentationStatus(segmentation?.status) }}
          </p>
        </div>
        <div class="mt-2 grid gap-1 text-soft-foreground">
          <p>현재: <span class="font-mono">{{ segmentation?.current?.version ?? '-' }}</span></p>
          <p>저장: <span class="font-mono">{{ segmentation?.stored?.version ?? '-' }}</span></p>
          <p>세그먼트: {{ segmentation?.segment_count ?? '-' }}개</p>
          <p>생성일: {{ formatSegmentationGeneratedAt(segmentation?.generated_at) }}</p>
        </div>
      </div>

      <div class="mt-4 rounded-lg bg-muted/60 px-3 py-2 text-xs">
        <p class="text-faint-foreground">프로젝트 ID</p>
        <p class="mt-1 break-all font-mono text-soft-foreground">{{ book.id }}</p>
      </div>
    </div>
  </div>
</template>
