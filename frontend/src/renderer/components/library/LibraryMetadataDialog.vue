<script lang="ts">
import { t, locale } from "../../i18n";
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
    return t("libraryMetadataDialog.characterCount", characterCount.toLocaleString(locale.value));
  }

  return "-";
}

function formatVoiceGenerationProgress(book: BookItem) {
  if (book.can_produce && !book.studio_progress) return book.progress_error ? t("libraryMetadataDialog.lookupFailed") : t("libraryMetadataDialog.calculating");
  const percent = props.voicePercent;
  const generated = book.studio_progress?.generated_count ?? Number(book.library?.voice_generated_count ?? 0);
  const total = book.studio_progress?.segment_count ?? Number(book.library?.voice_total_count ?? 0);
  if (total <= 0) {
    return "0%";
  }
  return `${Number(percent.toFixed(1))}% (${generated}/${total})`;
}

function formatChapterCount(book: BookItem) {
  return book.library?.chapter_count ? t("libraryMetadataDialog.itemCount", book.library.chapter_count) : "-";
}

function formatBooleanStatus(value: unknown) {
  if (value === undefined && props.book.can_produce) return props.book.progress_error ? t("libraryMetadataDialog.lookupFailed") : t("libraryMetadataDialog.checking");
  return value ? t("libraryMetadataDialog.ready") : t("libraryMetadataDialog.none");
}

function formatSegmentationStatus(status: string | undefined) {
  if (status === "current") return t("libraryMetadataDialog.upToDate");
  if (status === "stale") return t("libraryMetadataDialog.outdated");
  if (status === "unknown") return t("libraryMetadataDialog.unknown");
  return status || "-";
}

function formatSegmentationGeneratedAt(value: string | undefined) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(locale.value);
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
          <p class="text-xs font-semibold uppercase tracking-[0.2em] text-faint-foreground">{{ t("app.metadata") }}</p>
          <h3 class="mt-1 text-lg font-semibold text-foreground">
            {{ title }}
          </h3>
        </div>
        <button
          class="rounded-md px-2 py-1 text-sm text-faint-foreground transition-colors hover:bg-muted hover:text-soft-foreground"
          @click="emit('close')"
        >
          {{ t("libraryMetadataDialog.close") }}
        </button>
      </div>

      <div class="mt-4 grid gap-2 rounded-lg bg-muted/60 px-3 py-3 text-xs text-soft-foreground">
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.title") }}</p>
          <p class="min-w-0 break-words text-foreground">{{ title }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.author") }}</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.author) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">ISBN</p>
          <p class="min-w-0 break-all font-mono">{{ formatMetadataValue(book.metadata?.isbn) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.publisher") }}</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.publisher) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.publicationDate") }}</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.published) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">{{ t("app.language") }}</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.language) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.series") }}</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.series ?? book.metadata?.label) }}</p>
        </div>
        <div class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2">
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.volume") }}</p>
          <p class="min-w-0 break-words">{{ formatMetadataValue(book.metadata?.volume) }}</p>
        </div>
        <div
          v-if="book.metadata?.extent"
          class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2"
        >
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.length") }}</p>
          <p class="min-w-0 break-words">{{ book.metadata.extent }}</p>
        </div>
        <div
          v-if="metadataExternalIds(book).length > 0"
          class="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-2"
        >
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.externalID") }}</p>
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
          <p class="font-semibold text-muted-foreground">{{ t("libraryMetadataDialog.description") }}</p>
          <p class="min-w-0 break-words leading-5">{{ book.metadata.description }}</p>
        </div>
      </div>

      <LibraryBookNotes :key="book.id" :book-id="book.id" :editable="book.can_produce" />

      <div class="mt-4 grid grid-cols-2 gap-3 text-sm">
        <div class="rounded-lg bg-muted/60 px-3 py-2">
          <p class="text-[11px] uppercase tracking-[0.14em] text-faint-foreground">{{ t("libraryMetadataDialog.audioGenerated") }}</p>
          <p class="mt-1 text-foreground">{{ formatVoiceGenerationProgress(book) }}</p>
        </div>
        <div class="rounded-lg bg-muted/60 px-3 py-2">
          <p class="text-[11px] uppercase tracking-[0.14em] text-faint-foreground">{{ t("libraryMetadataDialog.characters") }}</p>
          <p class="mt-1 text-foreground">{{ formatCharacterCount(book) }}</p>
        </div>
        <div class="rounded-lg bg-muted/60 px-3 py-2">
          <p class="text-[11px] uppercase tracking-[0.14em] text-faint-foreground">{{ t("libraryMetadataDialog.chapters") }}</p>
          <p class="mt-1 text-foreground">{{ formatChapterCount(book) }}</p>
        </div>
      </div>

      <div class="mt-4 grid grid-cols-2 gap-2 text-xs">
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">{{ t("libraryMetadataDialog.sourceEPUB") }}</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.has_epub) }}</p>
        </div>
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">{{ t("libraryMetadataDialog.segments") }}</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.segments_v2_ready) }}</p>
        </div>
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">{{ t("libraryMetadataDialog.speakerLabels") }}</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.speaker_labels_ready) }}</p>
        </div>
        <div class="rounded-lg border border-border/60 px-3 py-2">
          <p class="text-faint-foreground">{{ t("app.timeline") }}</p>
          <p class="mt-1 font-medium text-soft-foreground">{{ formatBooleanStatus(book.status?.timeline_ready) }}</p>
        </div>
      </div>

      <div v-if="book.can_produce" class="mt-4 rounded-lg border border-border/60 px-3 py-2 text-xs">
        <div class="flex items-center justify-between gap-3">
          <p class="text-faint-foreground">{{ t("libraryMetadataDialog.segmentationRules") }}</p>
          <p
            class="font-semibold"
            :class="segmentation?.status === 'current' ? 'text-success' : segmentation?.status === 'stale' ? 'text-warning' : 'text-soft-foreground'"
          >
            {{ loading ? t("libraryMetadataDialog.checking") : formatSegmentationStatus(segmentation?.status) }}
          </p>
        </div>
        <div class="mt-2 grid gap-1 text-soft-foreground">
          <p>{{ t("libraryMetadataDialog.current") }} <span class="font-mono">{{ segmentation?.current?.version ?? '-' }}</span></p>
          <p>{{ t("libraryMetadataDialog.saved") }} <span class="font-mono">{{ segmentation?.stored?.version ?? '-' }}</span></p>
          <p>{{ t("libraryMetadataDialog.segmentCount", segmentation?.segment_count ?? '-') }}</p>
          <p>{{ t("libraryMetadataDialog.created", formatSegmentationGeneratedAt(segmentation?.generated_at)) }}</p>
        </div>
      </div>

      <div class="mt-4 rounded-lg bg-muted/60 px-3 py-2 text-xs">
        <p class="text-faint-foreground">{{ t("libraryMetadataDialog.projectID") }}</p>
        <p class="mt-1 break-all font-mono text-soft-foreground">{{ book.id }}</p>
      </div>
    </div>
  </div>
</template>
