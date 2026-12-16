<script setup lang="ts">
import { t, translateMessage } from "../../i18n";
import { computed } from "vue";
import { getTtsModel } from "../../lib/ttsModels";
import { useAppSettingsStore } from "../../store/appSettingsStore";
import { ChevronDown } from "lucide-vue-next";
import ViewerPanelSection from "./ViewerPanelSection.vue";
import type { TtsJobManifestSummary } from "./ViewerWorkspaceProduction.types";
import type { ChapterSegmentRange } from "../../lib/api";

const appSettingsStore = useAppSettingsStore();
const tts = computed(() => appSettingsStore.appSettings.tts);
const model = computed(() => getTtsModel(tts.value.checkpoint));

const props = defineProps<{
  collapsed: boolean;
  summary?: string;
  advancedCollapsed: boolean;
  batchStartSegmentNo: number | null;
  batchEndSegmentNo: number | null;
  batchChapterUid: string;
  chapterRanges: ChapterSegmentRange[];
  loadingChapters?: boolean;
  chapterError?: string;
  generationError?: string;
  settingsReady: boolean;
  batchIncludeUnprocessed: boolean;
  batchIncludeNeedsRegen: boolean;
  batchIncludeVoiceChanged: boolean;
  batchIncludeTtsChanged: boolean;
  batchIncludeCharacterChanged: boolean;
  batchIncludeGenerationSettingsChanged: boolean;
  batchForceFullRange: boolean;
  generating: boolean;
  loadingJobManifest?: boolean;
  jobManifest?: TtsJobManifestSummary | null;
}>();

const emit = defineEmits<{
  toggle: [];
  "toggle-advanced": [];
  "update-start": [event: Event];
  "update-end": [event: Event];
  "update-chapter": [event: Event];
  "reload-chapters": [];
  "update-include-unprocessed": [value: boolean];
  "update-include-needs-regen": [value: boolean];
  "update-include-voice-changed": [value: boolean];
  "update-include-tts-changed": [value: boolean];
  "update-include-character-changed": [value: boolean];
  "update-include-generation-settings-changed": [value: boolean];
  "update-force-full-range": [value: boolean];
  generate: [];
}>();

function handleIncludeUnprocessedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-unprocessed", target.checked);
}

function handleIncludeNeedsRegenChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-needs-regen", target.checked);
}

function handleIncludeVoiceChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-voice-changed", target.checked);
}

function handleIncludeTtsChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-tts-changed", target.checked);
}

function handleIncludeCharacterChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-character-changed", target.checked);
}

function handleIncludeGenerationSettingsChangedChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-include-generation-settings-changed", target.checked);
}

function handleForceFullRangeChange(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  emit("update-force-full-range", target.checked);
}

function statusLabel(status: string | null | undefined) {
  if (status === "completed") return t("batchGenerateSection.done");
  if (status === "cancelled") return t("globalTtsProgressHost.stop");
  if (status === "failed") return t("batchGenerateSection.failed");
  if (status === "finalizing") return t("batchGenerateSection.finishing");
  if (status === "running") return t("batchGenerateSection.progress");
  if (status === "planned") return t("batchGenerateSection.waiting");
  if (status === "run_dir_removed") return t("batchGenerateSection.workFilesCleared");
  return status || "-";
}

function jobErrorLabel() {
  const error = props.jobManifest?.error;
  const ui = error?.ui ?? error?.detail?.ui;
  return ui ? translateMessage(ui) : error?.message;
}

function shortJobId(jobId: string | null | undefined) {
  const normalized = String(jobId ?? "").trim();
  return normalized ? normalized.slice(0, 8) : "-";
}
</script>

<template>
  <ViewerPanelSection :title="t('batchGenerateSection.generateAudio')" :summary="summary" :collapsed="collapsed" @toggle="emit('toggle')">
    <label class="block space-y-1">
      <span class="text-xs text-muted-foreground">{{ t("batchGenerateSection.range") }}</span>
      <select
        class="h-9 w-full rounded-lg border border-border/70 bg-card px-2.5 text-sm text-foreground outline-none focus:border-primary"
        :disabled="loadingChapters || Boolean(chapterError)"
        :value="batchChapterUid"
        @change="emit('update-chapter', $event)"
      >
        <option value="">{{ t("batchGenerateSection.specifySegmentNumbers") }}</option>
        <option v-for="chapter in chapterRanges" :key="chapter.chapter_uid" :value="chapter.chapter_uid">
          {{ chapter.chapter_title || chapter.chapter_uid }} · {{ chapter.start_segment_no }}–{{ chapter.end_segment_no }}
        </option>
      </select>
    </label>
    <div v-if="!batchChapterUid" class="flex items-center gap-2">
      <input
        class="h-9 min-w-0 flex-1 rounded-lg border border-border/70 bg-card px-2.5 text-sm text-foreground outline-none focus:border-primary"
        type="number" min="1" :placeholder="t('batchGenerateSection.first')" :aria-label="t('batchGenerateSection.startSegment')"
        :value="batchStartSegmentNo ?? ''" @input="emit('update-start', $event)"
      >
      <span class="text-sm text-faint-foreground">~</span>
      <input
        class="h-9 min-w-0 flex-1 rounded-lg border border-border/70 bg-card px-2.5 text-sm text-foreground outline-none focus:border-primary"
        type="number" min="1" :placeholder="t('batchGenerateSection.end')" :aria-label="t('batchGenerateSection.endSegment')"
        :value="batchEndSegmentNo ?? ''" @input="emit('update-end', $event)"
      >
    </div>
    <div v-if="chapterError" class="text-xs text-destructive" role="alert">
      {{ chapterError }}
      <button type="button" class="ml-1 underline" @click="emit('reload-chapters')">{{ t("batchGenerateSection.reload") }}</button>
    </div>

    <div class="space-y-1">
      <span class="text-xs text-muted-foreground">{{ t("batchGenerateSection.target") }}</span>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-sm text-soft-foreground">
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeUnprocessed" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeUnprocessedChange">
          {{ t("batchGenerateSection.notGenerated") }}
        </label>
        <label class="flex items-center gap-1.5" :title="t('batchGenerateSection.speakerVoiceOrTextChangedOr')">
          <input :checked="batchIncludeNeedsRegen" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeNeedsRegenChange">
          {{ t("batchGenerateSection.needsRegeneration") }}
        </label>
        <button type="button" class="ml-auto flex items-center gap-0.5 text-xs text-muted-foreground hover:text-foreground" @click="emit('toggle-advanced')">
          {{ t("batchGenerateSection.filters") }}
          <ChevronDown :size="13" class="transition-transform" :class="advancedCollapsed ? '' : 'rotate-180'" />
        </button>
      </div>
      <div v-if="!advancedCollapsed" class="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 rounded-lg bg-muted/60 px-3 py-2.5 text-sm text-soft-foreground">
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeCharacterChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeCharacterChangedChange">
          {{ t("batchGenerateSection.speakerChanged") }}
        </label>
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeVoiceChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeVoiceChangedChange">
          {{ t("batchGenerateSection.voiceChanged") }}
        </label>
        <label class="flex items-center gap-1.5">
          <input :checked="batchIncludeTtsChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeTtsChangedChange">
          {{ t("batchGenerateSection.readingOrPausesChanged") }}
        </label>
        <label class="flex items-center gap-1.5" :title="t('batchGenerateSection.modelStepsOrOtherGenerationSettings')">
          <input :checked="batchIncludeGenerationSettingsChanged" :disabled="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary disabled:opacity-50" @change="handleIncludeGenerationSettingsChangedChange">
          {{ t("batchGenerateSection.generationSettingsChanged") }}
        </label>
        <label class="col-span-2 flex items-center gap-1.5 border-t border-border/50 pt-1.5" :title="t('batchGenerateSection.processAllEligibleSentencesInRange')">
          <input :checked="batchForceFullRange" type="checkbox" class="size-4 rounded border-border/70 text-primary" @change="handleForceFullRangeChange">
          {{ t("batchGenerateSection.regenerateEntireRange") }}
        </label>
      </div>
    </div>

    <p v-if="generationError && !chapterError" role="alert" class="text-xs text-destructive">{{ generationError }}</p>
    <div class="space-y-1.5 pt-1">
      <button
        type="button"
        class="w-full rounded-lg bg-primary px-3 py-2 text-sm font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        :disabled="generating || Boolean(generationError) || !settingsReady"
        @click="emit('generate')"
      >
        {{ generating ? t("batchGenerateSection.generating") : t("batchGenerateSection.reviewTargets") }}
      </button>
      <p class="text-center text-[11px] text-faint-foreground">{{ t("batchGenerateSection.generationSummary", model.label, tts.numSteps, tts.seedBase) }}</p>
    </div>

    <div v-if="loadingJobManifest || props.jobManifest" class="border-t border-border/50 pt-2.5 text-xs text-muted-foreground">
      <div class="flex items-center gap-2">
        <span>{{ t("batchGenerateSection.recentJobs") }}</span>
        <span class="font-semibold text-foreground">{{ loadingJobManifest ? t("batchGenerateSection.fetching") : statusLabel(props.jobManifest?.status) }}</span>
        <span>{{ t("batchGenerateSection.processed", props.jobManifest?.completed_segment_nos?.length ?? 0, props.jobManifest?.selected_count ?? 0) }}</span>
        <span>{{ t("batchGenerateSection.applied", props.jobManifest?.final_segment_nos?.length ?? props.jobManifest?.published_segments?.length ?? 0) }}</span>
        <span class="ml-auto font-mono text-faint-foreground">{{ shortJobId(props.jobManifest?.job_id) }}</span>
      </div>
      <p v-if="props.jobManifest?.error?.message" class="mt-1.5 rounded-md bg-destructive-soft px-2 py-1 text-destructive">{{ jobErrorLabel() }}</p>
    </div>
  </ViewerPanelSection>
</template>
