<script setup lang="ts">
import { t, locale } from "../../i18n";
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
  if (status === "current") return t("libraryMetadataDialog.upToDate");
  if (status === "stale") return t("libraryMetadataDialog.outdated");
  if (status === "unknown") return t("libraryMetadataDialog.unknown");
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
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}T/.test(value)) return new Date(value).toLocaleDateString(locale.value);
  return String(value);
}

const metadataRows = computed(() => {
  const metadata = displayedMetadata.value;
  return [
    [t("libraryMetadataDialog.author"), formatMetadataValue(metadata?.author)],
    [t("libraryMetadataDialog.publisher"), formatMetadataValue(metadata?.publisher)],
    [t("libraryMetadataDialog.publicationDate"), formatMetadataValue(metadata?.published)],
    [t("libraryMetadataDialog.series"), formatMetadataValue(metadata?.series ?? metadata?.label)],
    [t("libraryMetadataDialog.volume"), formatMetadataValue(metadata?.volume)],
    ["ISBN", formatMetadataValue(metadata?.isbn)],
    [t("app.language"), formatMetadataValue(metadata?.language)],
    [t("libraryMetadataDialog.length"), formatMetadataValue(metadata?.extent)],
    [t("packageExport.text"), formatCharacterCount(metadata?.character_count)],
    ...externalIds.value.map(([key, value]) => [key, String(value)]),
  ].filter(([, value]) => value && value !== "-");
});

function formatCharacterCount(value: number | null | undefined) {
  return value ? t("libraryMetadataDialog.characterCount", value.toLocaleString(locale.value)) : "-";
}

function formatAudioDuration(value: number | null | undefined) {
  const durationMs = Number(value);
  if (!Number.isFinite(durationMs) || durationMs < 0) return "-";

  const totalSeconds = Math.round(durationMs / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours > 0) return t("project.hoursMinutesSeconds", hours, minutes, seconds);
  if (minutes > 0) return t("project.minutesSeconds", minutes, seconds);
  return t("project.seconds", seconds);
}

const generatedAudioSummaryLabel = computed(() => {
  if (audioSummaryLoading.value) return t("project.loading");
  if (audioSummaryError.value) return t("project.checkFailed");
  const count = Math.max(0, Number(audioSummary.value?.generated_audio_count ?? 0));
  return t("project.count", formatAudioDuration(audioSummary.value?.total_duration_ms ?? 0), count.toLocaleString(locale.value));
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
      t("project.couldNotLoadSegmentationRuleStatus"),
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
      t("project.couldNotLoadProjectMetadata"),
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
      t("project.couldNotRefreshMetadata"),
    );
    if (props.bookId !== bookId) return;
    currentBook.value = payload.book ?? currentBook.value;
    metadataResult.value = payload.metadata ?? null;
    metadataMessage.value = payload.lookup?.auto_applied === false
      ? t("project.noMatchQualifiedForAutomaticUse")
      : t("project.metadataRefreshed");
    emit("metadata-regenerated");
  } catch (error) {
    console.error(error);
    if (props.bookId === bookId) {
      metadataResult.value = null;
      metadataMessage.value = error instanceof Error ? error.message : t("project.couldNotRefreshMetadata");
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
          <p class="text-sm font-semibold leading-5 text-foreground">{{ bookLoading ? t("libraryBookNotes.loading") : displayedTitle }}</p>
        </div>
        <button
          type="button"
          class="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
          :disabled="metadataBusy"
          :title="t('project.lookUpTitleAuthorISBNAnd')"
          @click="regenerateMetadata"
        >
          <RefreshCw :size="13" :class="metadataBusy ? 'animate-spin' : ''" />
          {{ metadataBusy ? t("batchGenerateSection.fetching") : t("project.refresh") }}
        </button>
      </div>
      <dl class="grid grid-cols-[4rem_minmax(0,1fr)] gap-x-3 gap-y-1.5 border-t border-border/50 px-4 py-3 text-xs">
        <template v-for="[label, value] in metadataRows" :key="label">
          <dt class="text-faint-foreground">{{ label }}</dt>
          <dd class="break-words text-foreground">{{ value }}</dd>
        </template>
        <dt class="text-faint-foreground">{{ t("project.generatedAudio") }}</dt>
        <dd :class="audioSummaryError ? 'text-destructive' : 'text-foreground'" :title="audioSummaryError || undefined">{{ generatedAudioSummaryLabel }}</dd>
        <template v-if="displayedMetadata?.description">
          <dt class="text-faint-foreground">{{ t("libraryMetadataDialog.description") }}</dt>
          <dd class="break-words leading-5 text-soft-foreground">{{ displayedMetadata.description }}</dd>
        </template>
      </dl>
      <p v-if="metadataMessage" class="border-t border-border/50 px-4 py-2 text-xs" :class="metadataResult ? 'text-success' : 'text-destructive'">
        {{ metadataMessage }}<span v-if="displayedMetadata?.metadata_lookup?.rejected_count" class="text-muted-foreground"> {{ t("project.exclusions", displayedMetadata.metadata_lookup.rejected_count) }}</span>
      </p>
    </section>

    <section class="flex items-center gap-2 rounded-xl border border-border/60 bg-card/75 px-4 py-3">
      <p class="flex-1 text-sm font-semibold text-foreground">{{ t("project.segmentStructure") }}</p>
      <span class="text-xs font-semibold" :class="segmentationStatusClass">{{ segmentationStatusLoading ? t("libraryMetadataDialog.checking") : segmentationStatusLabel }}</span>
      <button
        type="button"
        class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
        :disabled="documentV2Busy"
        :title="t('project.recalculateDocumentAndSegmentsFromThe')"
        @click="$emit('bootstrap-document-v2')"
      >
        <Wrench :size="13" />
        {{ documentV2Busy ? t("project.rebuilding") : t("project.rebuild") }}
      </button>
    </section>
  </div>
</template>
