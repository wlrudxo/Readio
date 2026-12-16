<script setup lang="ts">
import { t, locale } from "../../i18n";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import ViewerProductionBatchGenerateSection from "./ViewerProductionBatchGenerateSection.vue";
import ViewerProductionCharacterCastSection from "./ViewerProductionCharacterCastSection.vue";
import ViewerProductionSegmentsSection from "./ViewerProductionSegmentsSection.vue";
import ViewerProductionTtsRulesSection from "./ViewerProductionTtsRulesSection.vue";
import ViewerRubySettings from "./ViewerRubySettings.vue";
import ViewerPackageExport from "./ViewerPackageExport.vue";
import type { TtsJobManifestSummary, TtsRulesPreviewPayload, TtsSegmentViewItem } from "./ViewerWorkspaceProduction.types";
import { useProductionCharacterCast } from "./useProductionCharacterCast";
import { useProductionTtsRules } from "./useProductionTtsRules";
import { getAppConfig, patchAppConfig, type AppConfigProductionDefaults, type ChapterSegmentRange } from "../../lib/api";
import { localAudioUrl } from "../../lib/electronBridge";
import { runTtsStreamJob } from "../../lib/ttsStreamJob";
import { buildTtsSynthesisRequestSettings } from "../../lib/ttsRequest";
import { useAppSettingsStore } from "../../store/appSettingsStore";

const props = defineProps<{
  bookId: string;
  loadingTtsSegment: boolean;
  selectedTtsSegment: TtsSegmentViewItem | null;
  hasTtsSegments: boolean;
  ttsStatusEnabled: boolean;
  generatingBatchTts?: boolean;
  loadingTtsJobManifest?: boolean;
  ttsJobManifest?: TtsJobManifestSummary | null;
  chapterRanges: ChapterSegmentRange[];
  loadingChapterRanges: boolean;
  chapterRangesError: string;
}>();

const emit = defineEmits<{
  "generate-tts-range": [payload: {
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
  }];
  "character-cast-saved": [];
  "tts-rules-saved": [];
  "reload-status-index": [];
}>();

type TtsRulesSampleResult = {
  audio_path: string;
  tts_text: string;
  seed_base: number;
  num_steps: number;
  generated_at: string;
};

const appSettingsStore = useAppSettingsStore();

const audiobookCharactersCollapsed = ref(true);
const ttsRulesCollapsed = ref(true);
const projectTtsRulesCollapsed = ref(true);
const globalTtsRulesCollapsed = ref(true);
const ttsSegmentsCollapsed = ref(true);
const ttsBatchGenerateCollapsed = ref(true);
const ttsBatchGenerateAdvancedCollapsed = ref(true);
const batchStartSegmentNo = ref<number | null>(null);
const batchEndSegmentNo = ref<number | null>(null);
const batchChapterUid = ref("");
// Chapter ranges come with the viewer's status index, so they refresh after every generation.
const chapterRanges = computed(() => props.chapterRanges);
const chapterRangesLoading = computed(() => props.loadingChapterRanges);
const chapterRangesError = computed(() => props.chapterRangesError);
const rubySettingsReady = ref(false);
const batchIncludeUnprocessed = ref(true);
const batchIncludeNeedsRegen = ref(true);
const batchIncludeVoiceChanged = ref(false);
const batchIncludeTtsChanged = ref(false);
const batchIncludeCharacterChanged = ref(false);
const batchIncludeGenerationSettingsChanged = ref(false);
const batchForceFullRange = ref(false);
const ttsRulesSampleGenerating = ref(false);
const ttsRulesSampleMessage = ref("");
const ttsRulesSampleResult = ref<TtsRulesSampleResult | null>(null);
const ttsRulesSampleAudioRevision = ref(0);
let productionDefaultsHydrated = false;
let applyingProductionDefaults = false;
let productionDefaultsPersistTimer: ReturnType<typeof window.setTimeout> | null = null;

const defaultProductionDefaults: AppConfigProductionDefaults = {
  includeUnprocessed: true,
  includeNeedsRegen: true,
  includeVoiceChanged: false,
  includeTtsChanged: false,
  includeCharacterChanged: false,
  includeGenerationSettingsChanged: false,
  forceFullRange: false,
};

function normalizeProductionDefaults(raw?: Partial<AppConfigProductionDefaults> | null): AppConfigProductionDefaults {
  return {
    includeUnprocessed: raw?.includeUnprocessed ?? defaultProductionDefaults.includeUnprocessed,
    includeNeedsRegen: raw?.includeNeedsRegen ?? defaultProductionDefaults.includeNeedsRegen,
    includeVoiceChanged: raw?.includeVoiceChanged ?? defaultProductionDefaults.includeVoiceChanged,
    includeTtsChanged: raw?.includeTtsChanged ?? defaultProductionDefaults.includeTtsChanged,
    includeCharacterChanged: raw?.includeCharacterChanged ?? defaultProductionDefaults.includeCharacterChanged,
    includeGenerationSettingsChanged:
      raw?.includeGenerationSettingsChanged ?? defaultProductionDefaults.includeGenerationSettingsChanged,
    forceFullRange: raw?.forceFullRange ?? defaultProductionDefaults.forceFullRange,
  };
}

function currentProductionDefaults(): AppConfigProductionDefaults {
  return {
    includeUnprocessed: batchIncludeUnprocessed.value,
    includeNeedsRegen: batchIncludeNeedsRegen.value,
    includeVoiceChanged: batchIncludeVoiceChanged.value,
    includeTtsChanged: batchIncludeTtsChanged.value,
    includeCharacterChanged: batchIncludeCharacterChanged.value,
    includeGenerationSettingsChanged: batchIncludeGenerationSettingsChanged.value,
    forceFullRange: batchForceFullRange.value,
  };
}

function applyProductionDefaults(defaults: AppConfigProductionDefaults) {
  batchIncludeUnprocessed.value = defaults.includeUnprocessed;
  batchIncludeNeedsRegen.value = defaults.includeNeedsRegen;
  batchIncludeVoiceChanged.value = defaults.includeVoiceChanged;
  batchIncludeTtsChanged.value = defaults.includeTtsChanged;
  batchIncludeCharacterChanged.value = defaults.includeCharacterChanged;
  batchIncludeGenerationSettingsChanged.value = defaults.includeGenerationSettingsChanged;
  batchForceFullRange.value = defaults.forceFullRange;
}

const selectedBatchChapter = computed(() =>
  chapterRanges.value.find((chapter) => chapter.chapter_uid === batchChapterUid.value) ?? null,
);
const productionSummary = computed(() => {
  if (!chapterRanges.value.length) return undefined;
  const count = (key: "generated_audio_count" | "audio_required_count" | "needs_regen_count" | "settings_changed_count") =>
    chapterRanges.value.reduce((sum, chapter) => sum + (chapter[key] ?? 0), 0);
  const needsRegen = count("needs_regen_count");
  const settingsChanged = count("settings_changed_count");
  return `${count("generated_audio_count").toLocaleString(locale.value)} / ${count("audio_required_count").toLocaleString(locale.value)}`
    + (needsRegen ? t("production.regenerate", needsRegen.toLocaleString(locale.value)) : "")
    + (settingsChanged ? t("production.settingsDiffer", settingsChanged.toLocaleString(locale.value)) : "");
});
const batchGenerationError = computed(() => {
  if (chapterRangesLoading.value) return t("production.loadingChapterRange");
  if (chapterRangesError.value) return chapterRangesError.value;
  if (batchChapterUid.value && !selectedBatchChapter.value) return t("production.checkSelectedChapters");
  if (!batchChapterUid.value) {
    const start = batchStartSegmentNo.value;
    const end = batchEndSegmentNo.value;
    if ([start, end].some((value) => value !== null && (!Number.isInteger(value) || value < 1))) {
      return t("production.enterAPositiveSentenceNumber");
    }
    if (start !== null && end !== null && start > end) return t("production.endMustBeAtLeastThe");
  }
  if (!batchForceFullRange.value && ![
    batchIncludeUnprocessed.value, batchIncludeNeedsRegen.value, batchIncludeVoiceChanged.value,
    batchIncludeTtsChanged.value, batchIncludeCharacterChanged.value, batchIncludeGenerationSettingsChanged.value,
  ].some(Boolean)) return t("production.selectAtLeastOneTarget");
  return "";
});

async function loadProductionDefaults() {
  try {
    const config = await getAppConfig();
    applyingProductionDefaults = true;
    applyProductionDefaults(normalizeProductionDefaults(config.production_defaults));
    // Watchers run on the next flush; keep the guard until then so loading never saves.
    await nextTick();
  } catch (error) {
    // Keep defaults when the backend config is not ready.
    console.error("Failed to load production defaults", error);
  } finally {
    applyingProductionDefaults = false;
    productionDefaultsHydrated = true;
  }
}

const {
  voiceReferenceOptions,
  audiobookCharacters,
  speakerLabelCounts,
  castReady,
  loadAudiobookCharacters,
  loadingAudiobookConfig,
  savingAudiobookConfig,
  audiobookMessage,
  loadReferenceVoiceOptions,
  loadSpeakerLabelCounts,
  addCharacter,
  removeCharacter,
  persistCharacterKey,
  updateCharacterName,
  persistCharacterName,
  updateCharacterVoice,
} = useProductionCharacterCast(() => props.bookId, {
  onSaved: () => emit("character-cast-saved"),
});

const {
  rulesReady,
  loadTtsRules,
  loadingTtsRules,
  savingTtsRules,
  ttsRulesMessage,
  ttsRulesPreviewInput,
  ttsRulesPreviewResult,
  previewingTtsRules,
  projectTtsRules,
  globalTtsRules,
  previewTtsRules,
  addTtsRule,
  removeTtsRule,
  updateTtsRuleMode,
  updateTtsRulePattern,
  persistTtsRulePattern,
  updateTtsRuleReplace,
  persistTtsRuleReplace,
  updateTtsRulePause,
  persistTtsRulePause,
  updateTtsRulesPreviewInput,
} = useProductionTtsRules(() => props.bookId, {
  onSaved: () => emit("tts-rules-saved"),
});

const ttsRulesSampleAudioSource = computed(() => {
  const audioPath = ttsRulesSampleResult.value?.audio_path;
  return audioPath ? localAudioUrl(audioPath, ttsRulesSampleAudioRevision.value) : "";
});

function toggleAudiobookCharactersCollapsed() {
  audiobookCharactersCollapsed.value = !audiobookCharactersCollapsed.value;
  if (!audiobookCharactersCollapsed.value) {
    void loadSpeakerLabelCounts();
  }
}

function toggleTtsRulesCollapsed() {
  ttsRulesCollapsed.value = !ttsRulesCollapsed.value;
}

function toggleProjectTtsRulesCollapsed() {
  projectTtsRulesCollapsed.value = !projectTtsRulesCollapsed.value;
}

function toggleGlobalTtsRulesCollapsed() {
  globalTtsRulesCollapsed.value = !globalTtsRulesCollapsed.value;
}

function toggleTtsSegmentsCollapsed() {
  ttsSegmentsCollapsed.value = !ttsSegmentsCollapsed.value;
}

function toggleTtsBatchGenerateCollapsed() {
  ttsBatchGenerateCollapsed.value = !ttsBatchGenerateCollapsed.value;
}

function toggleTtsBatchGenerateAdvancedCollapsed() {
  ttsBatchGenerateAdvancedCollapsed.value = !ttsBatchGenerateAdvancedCollapsed.value;
}

function updateBatchStartSegmentNo(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  batchStartSegmentNo.value = target.value ? Number(target.value) : null;
}

function updateBatchEndSegmentNo(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  batchEndSegmentNo.value = target.value ? Number(target.value) : null;
}

function updateBatchChapter(event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  batchChapterUid.value = target.value;
}

function emitBatchGenerate() {
  if (batchGenerationError.value || !rubySettingsReady.value) return;
  const forceFullRange = batchForceFullRange.value;
  emit("generate-tts-range", {
    startSegmentNo: batchStartSegmentNo.value,
    endSegmentNo: batchEndSegmentNo.value,
    chapterUid: batchChapterUid.value || null,
    includeUnprocessed: forceFullRange ? false : batchIncludeUnprocessed.value,
    includeNeedsRegen: forceFullRange ? false : batchIncludeNeedsRegen.value,
    includeVoiceChanged: forceFullRange ? false : batchIncludeVoiceChanged.value,
    includeTtsChanged: forceFullRange ? false : batchIncludeTtsChanged.value,
    includeCharacterChanged: forceFullRange ? false : batchIncludeCharacterChanged.value,
    includeGenerationSettingsChanged: forceFullRange ? false : batchIncludeGenerationSettingsChanged.value,
  });
}

function resolveTtsRulesSampleText(payload: TtsRulesPreviewPayload | null) {
  if (!payload || payload.skip_tts) {
    return "";
  }
  return String(payload.tts_text ?? "").trim();
}

async function generateTtsRulesSample(input: { useRandomSeed?: boolean } = {}) {
  const refAudio = appSettingsStore.appSettings.ttsSampleVoice;
  if (!refAudio) {
    ttsRulesSampleMessage.value = t("production.chooseASampleVoiceInTTS");
    return;
  }
  if (!ttsRulesPreviewInput.value.trim()) {
    ttsRulesSampleMessage.value = t("production.enterTextToPreview");
    return;
  }

  ttsRulesSampleGenerating.value = true;
  ttsRulesSampleMessage.value = "";
  ttsRulesSampleResult.value = null;
  let streamJob: Awaited<ReturnType<typeof runTtsStreamJob<TtsRulesSampleResult>>> | null = null;
  try {
    const previewPayload = await previewTtsRules();
    const text = resolveTtsRulesSampleText(previewPayload);
    if (!text) {
      ttsRulesSampleMessage.value = previewPayload?.skip_tts
        ? t("production.noAudioForSkipTtsResults")
        : t("production.noConvertedTextToSynthesize");
      return;
    }

    const tts = appSettingsStore.appSettings.tts;
    const seedBase = input.useRandomSeed ? Math.floor(Math.random() * 2_000_000_000) : tts.seedBase;
    streamJob = await runTtsStreamJob<TtsRulesSampleResult>({
      endpoint: "/tts/sample/stream",
      title: t("production.generateTTSRuleSample"),
      initialDetail: t("production.preparingRuleSample"),
      total: 1,
      emptyBodyMessage: t("production.emptyRuleSampleStream"),
      errorPrefix: t("production.ruleSampleFailed"),
      errorMessage: t("production.couldNotGenerateRuleSample"),
      progressDetail: () => t("production.synthesizingRuleSample"),
      request: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          ref_audio: refAudio,
          ...buildTtsSynthesisRequestSettings(tts, { seedBase }),
        }),
      },
    });

    if (!streamJob.result) {
      throw new Error(t("production.noRuleSampleResult"));
    }
    ttsRulesSampleResult.value = streamJob.result;
    ttsRulesSampleAudioRevision.value += 1;
    streamJob.finish(t("production.ruleSampleReady"));
  } catch (error) {
    streamJob?.fail(t("production.ruleSampleFailed"));
    ttsRulesSampleMessage.value = error instanceof Error ? error.message : t("production.couldNotGenerateRuleSample");
  } finally {
    ttsRulesSampleGenerating.value = false;
  }
}

function updateBatchIncludeUnprocessed(value: boolean) {
  batchIncludeUnprocessed.value = value;
}

function updateBatchIncludeNeedsRegen(value: boolean) {
  batchIncludeNeedsRegen.value = value;
}

function updateBatchIncludeVoiceChanged(value: boolean) {
  batchIncludeVoiceChanged.value = value;
}

function updateBatchIncludeTtsChanged(value: boolean) {
  batchIncludeTtsChanged.value = value;
}

function updateBatchIncludeCharacterChanged(value: boolean) {
  batchIncludeCharacterChanged.value = value;
}

function updateBatchIncludeGenerationSettingsChanged(value: boolean) {
  batchIncludeGenerationSettingsChanged.value = value;
}

function updateBatchForceFullRange(value: boolean) {
  batchForceFullRange.value = value;
}

function formatDurationSeconds(durationMs: number | null | undefined) {
  const normalized = Number(durationMs);
  if (!Number.isFinite(normalized) || normalized < 0) {
    return "-";
  }
  return `${(normalized / 1000).toFixed(1)}s`;
}

onMounted(() => {
  void loadReferenceVoiceOptions();
  void loadProductionDefaults();
});

watch(
  () => props.bookId,
  () => {
    batchChapterUid.value = "";
  },
);

watch(
  [
    batchIncludeUnprocessed,
    batchIncludeNeedsRegen,
    batchIncludeVoiceChanged,
    batchIncludeTtsChanged,
    batchIncludeCharacterChanged,
    batchIncludeGenerationSettingsChanged,
    batchForceFullRange,
  ],
  () => {
    if (applyingProductionDefaults || !productionDefaultsHydrated) {
      return;
    }
    if (productionDefaultsPersistTimer) {
      window.clearTimeout(productionDefaultsPersistTimer);
    }
    productionDefaultsPersistTimer = window.setTimeout(() => {
      productionDefaultsPersistTimer = null;
      void patchAppConfig({ production_defaults: currentProductionDefaults() });
    }, 150);
  },
);

onBeforeUnmount(() => {
  if (productionDefaultsPersistTimer) {
    window.clearTimeout(productionDefaultsPersistTimer);
    productionDefaultsPersistTimer = null;
  }
});
</script>

<template>
  <div class="space-y-3">
    <ViewerProductionSegmentsSection
      :collapsed="ttsSegmentsCollapsed"
      :tts-status-enabled="props.ttsStatusEnabled"
      :loading-tts-segment="props.loadingTtsSegment"
      :selected-tts-segment="props.selectedTtsSegment"
      :has-tts-segments="props.hasTtsSegments"
      :format-duration-seconds="formatDurationSeconds"
      @toggle="toggleTtsSegmentsCollapsed"
    />

    <ViewerProductionBatchGenerateSection
      :collapsed="ttsBatchGenerateCollapsed"
      :summary="productionSummary"
      :advanced-collapsed="ttsBatchGenerateAdvancedCollapsed"
      :batch-start-segment-no="batchStartSegmentNo"
      :batch-end-segment-no="batchEndSegmentNo"
      :batch-chapter-uid="batchChapterUid"
      :chapter-ranges="chapterRanges"
      :loading-chapters="chapterRangesLoading"
      :chapter-error="chapterRangesError"
      :generation-error="batchGenerationError"
      :settings-ready="rubySettingsReady"
      :batch-include-unprocessed="batchIncludeUnprocessed"
      :batch-include-needs-regen="batchIncludeNeedsRegen"
      :batch-include-voice-changed="batchIncludeVoiceChanged"
      :batch-include-tts-changed="batchIncludeTtsChanged"
      :batch-include-character-changed="batchIncludeCharacterChanged"
      :batch-include-generation-settings-changed="batchIncludeGenerationSettingsChanged"
      :batch-force-full-range="batchForceFullRange"
      :generating="Boolean(props.generatingBatchTts)"
      :loading-job-manifest="Boolean(props.loadingTtsJobManifest)"
      :job-manifest="props.ttsJobManifest"
      @toggle="toggleTtsBatchGenerateCollapsed"
      @toggle-advanced="toggleTtsBatchGenerateAdvancedCollapsed"
      @update-start="updateBatchStartSegmentNo"
      @update-end="updateBatchEndSegmentNo"
      @update-chapter="updateBatchChapter"
      @reload-chapters="emit('reload-status-index')"
      @update-include-unprocessed="updateBatchIncludeUnprocessed"
      @update-include-needs-regen="updateBatchIncludeNeedsRegen"
      @update-include-voice-changed="updateBatchIncludeVoiceChanged"
      @update-include-tts-changed="updateBatchIncludeTtsChanged"
      @update-include-character-changed="updateBatchIncludeCharacterChanged"
      @update-include-generation-settings-changed="updateBatchIncludeGenerationSettingsChanged"
      @update-force-full-range="updateBatchForceFullRange"
      @generate="emitBatchGenerate"
    />

    <ViewerProductionCharacterCastSection
      :collapsed="audiobookCharactersCollapsed"
      :ready="castReady"
      @retry="loadAudiobookCharacters"
      :loading="loadingAudiobookConfig"
      :saving="savingAudiobookConfig"
      :message="audiobookMessage"
      :characters="audiobookCharacters"
      :speaker-label-counts="speakerLabelCounts"
      :voice-reference-options="voiceReferenceOptions"
      @toggle="toggleAudiobookCharactersCollapsed"
      @add="addCharacter"
      @remove="removeCharacter"
      @persist-key="persistCharacterKey"
      @update-name="updateCharacterName"
      @persist-name="persistCharacterName"
      @update-voice="updateCharacterVoice"
    />

    <ViewerProductionTtsRulesSection
      :collapsed="ttsRulesCollapsed"
      :project-collapsed="projectTtsRulesCollapsed"
      :global-collapsed="globalTtsRulesCollapsed"
      :ready="rulesReady"
      @retry="loadTtsRules"
      :loading="loadingTtsRules"
      :saving="savingTtsRules"
      :message="ttsRulesMessage"
      :previewing="previewingTtsRules"
      :preview-input="ttsRulesPreviewInput"
      :preview-result="ttsRulesPreviewResult"
      :sample-generating="ttsRulesSampleGenerating"
      :sample-message="ttsRulesSampleMessage"
      :sample-audio-source="ttsRulesSampleAudioSource"
      :project-rules="projectTtsRules"
      :global-rules="globalTtsRules"
      @toggle="toggleTtsRulesCollapsed"
      @toggle-project="toggleProjectTtsRulesCollapsed"
      @toggle-global="toggleGlobalTtsRulesCollapsed"
      @update-preview-input="updateTtsRulesPreviewInput"
      @preview="previewTtsRules"
      @generate-sample="generateTtsRulesSample"
      @add-rule="addTtsRule"
      @remove-rule="removeTtsRule"
      @update-mode="updateTtsRuleMode"
      @update-pattern="updateTtsRulePattern"
      @persist-pattern="persistTtsRulePattern"
      @update-replace="updateTtsRuleReplace"
      @persist-replace="persistTtsRuleReplace"
      @update-pause="updateTtsRulePause"
      @persist-pause="persistTtsRulePause"
    >
      <template #ruby>
        <ViewerRubySettings :key="props.bookId" :book-id="props.bookId" @ready="rubySettingsReady = $event" @saved="emit('tts-rules-saved')" />
      </template>
    </ViewerProductionTtsRulesSection>

    <ViewerPackageExport :chapter-ranges="chapterRanges" :book-id="props.bookId" :generating="props.generatingBatchTts" />
  </div>
</template>
