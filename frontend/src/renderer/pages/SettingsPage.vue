<script setup lang="ts">
import { t } from "../i18n";
import { selectTtsModel } from "../lib/ttsModels";
import { computed, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { BadgeQuestionMark } from "lucide-vue-next";
import HelpDialog, { type HelpDialogSection } from "../components/layout/HelpDialog.vue";
import SettingsAppPanel from "../components/settings/SettingsAppPanel.vue";
import SettingsTtsPanel from "../components/settings/SettingsTtsPanel.vue";
import SettingsVoiceLibraryPanel from "../components/settings/SettingsVoiceLibraryPanel.vue";
import type {
  DataDirPayload,
  MaintenanceResult,
  ReferenceVoiceItem,
  TtsSampleResult,
} from "../components/settings/settingsTypes";
import { fetchJson } from "../lib/api";
import { playCompletionSound } from "../lib/completionSound";
import { invokeElectron, localAudioUrl } from "../lib/electronBridge";
import { runTtsStreamJob } from "../lib/ttsStreamJob";
import { buildTtsSynthesisRequestSettings } from "../lib/ttsRequest";
import { invalidateViewerDocumentCache } from "../composables/useViewerDocument";
import {
  completionSoundOptions,
  defaultTtsAppSettings,
  useAppSettingsStore,
  type TtsCfgGuidanceMode,
  type TtsAppSettings,
} from "../store/appSettingsStore";
import { useConfirmStore } from "../store/confirmStore";
import { useToastStore } from "../store/toastStore";

type SettingsTab = "app" | "tts" | "voice";
const DEFAULT_SETTINGS_TAB: SettingsTab = "app";

const route = useRoute();
const appSettingsStore = useAppSettingsStore();
const confirmStore = useConfirmStore();
const toastStore = useToastStore();
const appHelpDialogOpen = ref(false);
const ttsHelpDialogOpen = ref(false);
const ttsSettingsDraft = ref<TtsAppSettings>(cloneTtsSettings(appSettingsStore.appSettings.tts));
const ttsSettingsMessage = ref("");
const maintenanceBusy = ref<"update" | "reset" | "rebuild" | "metadata" | "orphan-scan" | "orphan-cleanup" | null>(null);

const referenceVoices = ref<ReferenceVoiceItem[]>([]);
const selectedSampleVoice = ref(appSettingsStore.appSettings.ttsSampleVoice);
const sampleText = ref("ランニング中の柔道部が通り過ぎるのを待ってから、");
const sampleGenerating = ref(false);
const sampleMessage = ref("");
const sampleResult = ref<TtsSampleResult | null>(null);
const sampleAudioRevision = ref(0);
const dataDirCurrent = ref("");
const dataDirConfigured = ref("");
const dataDirDraft = ref("");
const dataDirConfigPath = ref("");
const dataDirMessage = ref("");
const dataDirSaving = ref(false);
const orphanMediaResult = ref<MaintenanceResult | null>(null);
const appSettingsErrors = computed(() =>
  [
    appSettingsStore.appSettingsLoadError,
    appSettingsStore.appSettingsPersistError,
  ].filter(Boolean),
);

const settingsSections: Array<{
  value: SettingsTab;
  label: string;
  title: string;
}> = [
  {
    value: "app",
    get label() { return t("settings.appSettings"); },
    get title() { return t("settings.appSettings"); },
  },
  {
    value: "tts",
    get label() { return t("settings.ttsSettings"); },
    get title() { return t("settings.ttsSettings"); },
  },
  {
    value: "voice",
    get label() { return t("settings.voiceSettings"); },
    get title() { return t("settings.voiceSettings"); },
  },
];

const validTabs = new Set<SettingsTab>(settingsSections.map((section) => section.value));

const currentTab = computed<SettingsTab>(() => {
  const queryTab = route.query.tab;
  const tab = typeof queryTab === "string" ? (queryTab as SettingsTab) : DEFAULT_SETTINGS_TAB;
  return validTabs.has(tab) ? tab : DEFAULT_SETTINGS_TAB;
});

const activeSection = computed(() => {
  return (
    settingsSections.find((section) => section.value === currentTab.value) ??
    settingsSections.find((section) => section.value === DEFAULT_SETTINGS_TAB) ??
    settingsSections[0]
  );
});

const ttsSettingsDirty = computed(() => {
  return JSON.stringify(ttsSettingsDraft.value) !== JSON.stringify(appSettingsStore.appSettings.tts);
});

const sampleAudioSource = computed(() => {
  const audioPath = sampleResult.value?.audio_path;
  return audioPath ? localAudioUrl(audioPath, sampleAudioRevision.value) : "";
});

const dataDirDirty = computed(() => {
  return dataDirDraft.value.trim() !== "" && dataDirDraft.value.trim() !== dataDirConfigured.value;
});

const appHelpSections: HelpDialogSection[] = [
  {
    get title() { return t("settings.displayAndNotifications"); },
    items: [
      {
        get label() { return t("settingsAppPanel.hideArtwork"); },
        get description() { return t("settings.hideCoversReaderImagesAndOther"); },
      },
      {
        get label() { return t("settings.completionSound"); },
        get description() { return t("settings.playAWindowsSoundWhenTTS"); },
      },
    ],
  },
  {
    get title() { return t("settings.projectMaintenance"); },
    items: [
      {
        get label() { return t("settingsAppPanel.updateAllProjects"); },
        get description() { return t("settings.upgradeOnlyOldOrStaleDocument"); },
      },
      {
        get label() { return t("settingsAppPanel.rebuildAllSegments"); },
        get description() { return t("settings.rebuildOnlySegmentStructureForAll"); },
      },
      {
        get label() { return t("settingsAppPanel.resetAllOutputs"); },
        get description() { return t("settings.deleteGeneratedAudioAndLabelsThen"); },
      },
      {
        get label() { return t("settings.cleanOrphanedMedia"); },
        get description() { return t("settings.findAndClearGeneratedAudioAnd"); },
      },
    ],
  },
];

const ttsHelpSections: HelpDialogSection[] = [
  {
    get title() { return t("settings.generationDefaults"); },
    items: [
      {
        get label() { return t("settings.defaultSteps"); },
        get description() { return t("settings.synthesisIterationsDefaultsTo40And"); },
      },
      {
        get label() { return t("settingsTtsPanel.baseSeed"); },
        get description() { return t("settings.startingSeedForEachSegmentReusing"); },
      },
    ],
  },
  {
    get title() { return t("settings.runtime"); },
    items: [
      {
        get label() { return t("settings.inferencePrecision"); },
        get description() { return t("settings.modelAndCodecRunInBF16"); },
      },
    ],
  },
  {
    get title() { return t("settings.referenceProcessing"); },
    items: [
      {
        get label() { return t("settings.maxReferenceLengthS"); },
        get description() { return t("settings.maximumAudioUsedForLatentGeneration"); },
      },
      {
        get label() { return t("settings.referenceNormalizationDB"); },
        get description() { return t("settings.targetVolumeBeforeLatentEncodingTo"); },
      },
    ],
  },
  {
    get title() { return t("settings.samplingStability"); },
    items: [
      {
        get label() { return t("settings.speakerCfg"); },
        get description() { return t("settings.strengthOfSpeakerConditioningLowerIt"); },
      },
      {
        get label() { return t("settings.cfg"); },
        get description() { return t("settings.independentDefaultAppliesCFGPerCondition"); },
      },
      {
        get label() { return t("settings.truncation") + " / " + t("settings.rescale", "").trim(); },
        get description() { return t("settings.adjustInitialNoiseAndTemporalScore"); },
      },
    ],
  },
  {
    get title() { return t("settings.sentenceTransitions"); },
    items: [
      {
        get label() { return t("settings.sameParagraphPauseMs"); },
        get description() { return t("settings.silenceBetweenSentencesByTheSame"); },
      },
      {
        get label() { return t("settings.newParagraphPauseMs"); },
        get description() { return t("settings.silenceAtParagraphBreaksEvenWith"); },
      },
      {
        get label() { return t("settings.speakerChangePauseMs"); },
        get description() { return t("settings.silenceBetweenSpeakersIncreaseForMore"); },
      },
    ],
  },
];

function previewCompletionSound() {
  playCompletionSound(appSettingsStore.appSettings.completionSoundId);
}

async function loadDataDirSettings() {
  try {
    const payload = await fetchJson<DataDirPayload>(
      "/app-config/data-dir",
      undefined,
      t("settings.couldNotLoadDataFolderSettings"),
    );
    dataDirCurrent.value = payload.data_dir;
    dataDirConfigured.value = payload.configured_data_dir || payload.data_dir;
    dataDirDraft.value = dataDirConfigured.value;
    dataDirConfigPath.value = payload.local_config_path;
    dataDirMessage.value = "";
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : t("settings.couldNotLoadDataFolderSettings");
  }
}

async function pickDataDir() {
  try {
    const folder = await invokeElectron<string | null>("dialog:pick-folder");
    if (folder) {
      dataDirDraft.value = folder;
      dataDirMessage.value = "";
    }
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : t("settings.couldNotOpenFolderPicker");
  }
}

async function openCurrentDataDir() {
  const target = dataDirCurrent.value || dataDirDraft.value;
  if (!target) return;
  try {
    const result = await invokeElectron<{ ok: boolean; error?: string | null }>("shell:open-path", target);
    if (!result.ok) {
      dataDirMessage.value = result.error || t("settings.couldNotOpenDataFolder");
    }
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : t("settings.couldNotOpenDataFolder");
  }
}

async function saveDataDir() {
  if (!dataDirDraft.value.trim()) {
    dataDirMessage.value = t("settings.enterADataFolderPath");
    return;
  }
  dataDirSaving.value = true;
  try {
    const payload = await fetchJson<DataDirPayload>(
      "/app-config/data-dir",
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data_dir: dataDirDraft.value.trim() }),
      },
      t("settings.couldNotSaveDataFolderSettings"),
    );
    dataDirConfigured.value = payload.configured_data_dir;
    dataDirDraft.value = payload.configured_data_dir;
    dataDirConfigPath.value = payload.local_config_path;
    dataDirMessage.value = payload.restart_required
      ? t("settings.savedRestartTheAppToApply")
      : t("productionCharacterCast.saved");
  } catch (error) {
    dataDirMessage.value = error instanceof Error ? error.message : t("settings.couldNotSaveDataFolderSettings");
  } finally {
    dataDirSaving.value = false;
  }
}

function changeTtsModel(checkpoint: string) {
  ttsSettingsDraft.value = selectTtsModel(ttsSettingsDraft.value, checkpoint);
  ttsSettingsMessage.value = "";
}

function updateTtsNumberSetting(
  key: keyof Omit<
    TtsAppSettings,
    "checkpoint" | "modelSteps" | "precisionMode" | "cfgGuidanceMode" | "truncationFactor" | "rescaleK" | "rescaleSigma"
  >,
  event: Event,
) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    [key]: Number(target.value),
  };
  ttsSettingsMessage.value = "";
}

function updateTtsOptionalNumberSetting(
  key: "truncationFactor" | "rescaleK" | "rescaleSigma",
  event: Event,
) {
  const target = event.target;
  if (!(target instanceof HTMLInputElement)) return;
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    [key]: target.value.trim() === "" ? null : Number(target.value),
  };
  ttsSettingsMessage.value = "";
}

function updateTtsSelectSetting(key: "cfgGuidanceMode", event: Event) {
  const target = event.target;
  if (!(target instanceof HTMLSelectElement)) return;
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    [key]: target.value as TtsCfgGuidanceMode,
  };
  ttsSettingsMessage.value = "";
}

function openTtsHelpDialog() {
  ttsHelpDialogOpen.value = true;
}

function openAppHelpDialog() {
  appHelpDialogOpen.value = true;
}

function closeTtsHelpDialog() {
  ttsHelpDialogOpen.value = false;
}

function closeAppHelpDialog() {
  appHelpDialogOpen.value = false;
}

function cloneTtsSettings(settings: TtsAppSettings): TtsAppSettings {
  return { ...settings, modelSteps: { ...settings.modelSteps } };
}

function saveTtsSettings() {
  appSettingsStore.updateTtsSettings(ttsSettingsDraft.value);
  ttsSettingsDraft.value = cloneTtsSettings(appSettingsStore.appSettings.tts);
  ttsSettingsMessage.value = t("productionCharacterCast.saved");
}

function resetTtsSettingsDraft() {
  ttsSettingsDraft.value = cloneTtsSettings(defaultTtsAppSettings);
  ttsSettingsMessage.value = t("settings.defaultsRestoredSaveToApply");
}

function formatBytes(value: number | null | undefined) {
  const bytes = Number(value ?? 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let size = bytes;
  let unitIndex = 0;
  while (size >= 1024 && unitIndex < units.length - 1) {
    size /= 1024;
    unitIndex += 1;
  }
  return `${size.toFixed(unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}

async function loadReferenceVoices() {
  try {
    const payload = await fetchJson<{ items: ReferenceVoiceItem[] }>(
      "/voices/reference-files",
      undefined,
      t("settings.couldNotLoadVoiceSamples"),
    );
    referenceVoices.value = payload.items ?? [];
    const savedVoice = appSettingsStore.appSettings.ttsSampleVoice;
    const hasSavedVoice = referenceVoices.value.some((item) => item.path === savedVoice);
    if (hasSavedVoice) {
      selectedSampleVoice.value = savedVoice;
    } else if (!selectedSampleVoice.value && referenceVoices.value.length > 0) {
      const firstVoice = referenceVoices.value[0].path;
      selectedSampleVoice.value = firstVoice;
      appSettingsStore.updateAppSettings({ ttsSampleVoice: firstVoice });
    }
  } catch (error) {
    sampleMessage.value = error instanceof Error ? error.message : t("settings.couldNotLoadVoiceSamples");
  }
}

function setRandomSampleSeed() {
  ttsSettingsDraft.value = {
    ...ttsSettingsDraft.value,
    seedBase: Math.floor(Math.random() * 2_000_000_000),
  };
}

async function generateTtsSample() {
  if (!selectedSampleVoice.value || !sampleText.value.trim()) {
    sampleMessage.value = t("settings.enterAVoiceSampleAndText");
    return;
  }

  sampleGenerating.value = true;
  sampleMessage.value = "";
  sampleResult.value = null;
  let streamJob: Awaited<ReturnType<typeof runTtsStreamJob<TtsSampleResult>>> | null = null;
  try {
    const tts = ttsSettingsDraft.value;
    streamJob = await runTtsStreamJob<TtsSampleResult>({
      endpoint: "/tts/sample/stream",
      title: t("settings.generateTTSSample"),
      initialDetail: t("settings.preparingSample"),
      total: 1,
      emptyBodyMessage: t("settings.emptySampleStream"),
      errorPrefix: t("settings.sampleGenerationFailed"),
      errorMessage: t("settings.couldNotGenerateSample"),
      progressDetail: () => t("settings.synthesizingSample"),
      request: {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: sampleText.value,
          ref_audio: selectedSampleVoice.value,
          ...buildTtsSynthesisRequestSettings(tts),
        }),
      },
    });

    if (!streamJob.result) {
      throw new Error(t("settings.noSampleResult"));
    }
    sampleResult.value = streamJob.result;
    sampleAudioRevision.value += 1;
    streamJob.finish(t("settings.sampleReady"));
  } catch (error) {
    streamJob?.fail(t("settings.sampleGenerationFailed"));
    sampleMessage.value = error instanceof Error ? error.message : t("settings.couldNotGenerateSample");
  } finally {
    sampleGenerating.value = false;
  }
}

async function resetGeneratedArtifacts() {
  const confirmed = await confirmStore.openConfirm({
    title: t("settings.resetAllProjectOutputs"),
    message: t("settings.keepOriginalEPUBsCoversCastVoice"),
    details: [
      t("settings.generatedAudioFilesTimelinesAndExports"),
      t("settings.customSegmentationRulesAreKept"),
      t("settings.eachProjectCanBeOpenedImmediately"),
    ],
    confirmText: t("settingsAppPanel.reset"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "danger",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "reset";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/maintenance/reset-generated",
      { method: "POST" },
      t("settings.outputResetFailed"),
    );
    invalidateViewerDocumentCache();
    const failed = result.errors?.length ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0 ? t("settings.resetFailures", failed) : t("settings.projectsResetAndRebuilt", result.book_count ?? 0),
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("settings.outputResetFailed"),
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function updateDocumentV2Projects() {
  const confirmed = await confirmStore.openConfirm({
    title: t("settingsAppPanel.updateAllProjects"),
    message: t("settings.updateOnlyObsoleteOrStaleDocument"),
    details: [
      t("settings.skipUpToDateProjects"),
      t("settings.keepLabelsAndSegmentUidAudio"),
    ],
    confirmText: t("settings.update"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "warning",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "update";
  try {
    const streamJob = await runTtsStreamJob<MaintenanceResult>({
      endpoint: "/books/maintenance/update-document-v2/stream",
      request: { method: "POST" },
      title: t("settingsAppPanel.updateAllProjects"),
      initialDetail: t("settings.checkingProjectStatus"),
      total: 1,
      emptyBodyMessage: t("settings.emptyProjectUpdateResponse"),
      errorPrefix: t("settings.projectUpdateFailed"),
      errorMessage: t("settings.couldNotUpdateAllProjects"),
      completeDetail: t("settings.checkingUpdateResults"),
      progressDetail: () => t("settings.checkingProjectDocumentV2Status"),
    });
    const result = streamJob.result ?? {};
    invalidateViewerDocumentCache();
    const failed = result.errors?.length ?? 0;
    const updated = result.updated_count ?? 0;
    const skipped = result.skipped_count ?? 0;
    const summary = failed > 0 ? t("settings.updateFailures", failed) : t("settings.updatedSkipped", updated, skipped);
    streamJob.finish(summary);
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: summary,
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("settings.couldNotUpdateAllProjects"),
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function rebuildAllSegments() {
  const confirmed = await confirmStore.openConfirm({
    title: t("settingsAppPanel.rebuildAllSegments"),
    message: t("settings.runTheCurrentBookSSegment"),
    details: [
      t("settings.keepSpeakerLabelsTsvAndSegment"),
      t("settings.changedSegmentNumbersOrUIDsMay"),
    ],
    confirmText: t("settings.rebuildAll"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "warning",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "rebuild";
  try {
    const streamJob = await runTtsStreamJob<MaintenanceResult>({
      endpoint: "/books/maintenance/rebuild-segments/stream",
      request: { method: "POST" },
      title: t("settingsAppPanel.rebuildAllSegments"),
      initialDetail: t("settings.checkingProjects"),
      total: 1,
      emptyBodyMessage: t("settings.emptyBulkRebuildResponse"),
      errorPrefix: t("settings.bulkRebuildFailed"),
      errorMessage: t("settings.couldNotRebuildAllSegments"),
      completeDetail: t("settings.checkingRebuildResults"),
      progressDetail: () => t("settings.rebuildingProjectSegments"),
    });
    const result = streamJob.result ?? {};
    invalidateViewerDocumentCache();
    const failed = result.errors?.length ?? 0;
    streamJob.finish(failed > 0 ? t("settings.rebuildFailures", failed) : t("settings.projectsRebuilt", result.book_count ?? 0));
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0 ? t("settings.rebuildFailures", failed) : t("settings.projectsRebuilt", result.book_count ?? 0),
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("settings.couldNotRebuildAllSegments"),
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function regenerateAllMetadata() {
  const confirmed = await confirmStore.openConfirm({
    title: t("settings.rebuildAllMetadata"),
    message: t("settings.refreshBookJsonForEveryProject"),
    details: [
      t("settings.preferEPUBISBNOtherwiseMatchTitle"),
      t("settings.excludeMangaAndMatchesPublishedMuch"),
    ],
    confirmText: t("settings.rebuildAll"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "warning",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "metadata";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/metadata/regenerate",
      { method: "POST" },
      t("project.couldNotRefreshMetadata"),
    );
    const failed = result.errors?.length ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0 ? t("settings.metadataFailures", failed) : t("settings.projectsWithMetadataRebuilt", result.book_count ?? 0),
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("project.couldNotRefreshMetadata"),
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function scanOrphanGeneratedMedia() {
  maintenanceBusy.value = "orphan-scan";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/maintenance/orphan-generated-media",
      undefined,
      t("settings.orphanMediaScanFailed"),
    );
    orphanMediaResult.value = result;
    const failed = result.errors?.length ?? 0;
    const orphanCount = result.orphan_count ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0
        ? t("settings.scanFailures", failed)
        : t("settings.scanCompleteCandidates", orphanCount, formatBytes(result.size_bytes)),
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("settings.orphanMediaScanFailed"),
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

async function cleanupOrphanGeneratedMedia() {
  const orphanCount = orphanMediaResult.value?.orphan_count ?? 0;
  const confirmed = await confirmStore.openConfirm({
    title: t("settings.cleanOrphanedMedia"),
    message: t("settings.deleteGeneratedAudioTimelineEntriesAnd"),
    details: [
      orphanCount > 0 ? t("settings.candidatesInLastScan", orphanCount) : t("settings.scanAgainBeforeCleanup"),
      t("settings.keepOriginalEPUBsMetadataSegmentsAnd"),
    ],
    confirmText: t("settingsAppPanel.cleanUp"),
    cancelText: t("libraryBookNotes.cancel"),
    tone: "danger",
  });
  if (!confirmed) return;

  maintenanceBusy.value = "orphan-cleanup";
  try {
    const result = await fetchJson<MaintenanceResult>(
      "/books/maintenance/orphan-generated-media/cleanup",
      { method: "POST" },
      t("settings.orphanMediaCleanupFailed"),
    );
    orphanMediaResult.value = result;
    const failed = result.errors?.length ?? 0;
    const deleted = result.deleted_count ?? 0;
    toastStore.pushToast({
      type: failed > 0 ? "warning" : "success",
      message: failed > 0
        ? t("settings.cleanupFailures", failed)
        : t("settings.cleanupCompleteFilesDeleted", deleted, formatBytes(result.size_bytes)),
      durationMs: 4200,
    });
  } catch (error) {
    toastStore.pushToast({
      type: "error",
      message: error instanceof Error ? error.message : t("settings.orphanMediaCleanupFailed"),
      durationMs: 5200,
    });
  } finally {
    maintenanceBusy.value = null;
  }
}

watch(
  () => appSettingsStore.appSettings.tts,
  (value) => {
    if (!ttsSettingsDirty.value) {
      ttsSettingsDraft.value = cloneTtsSettings(value);
    }
  },
  { deep: true },
);

watch(selectedSampleVoice, (value) => {
  if (value !== appSettingsStore.appSettings.ttsSampleVoice) {
    appSettingsStore.updateAppSettings({ ttsSampleVoice: value });
  }
});

onMounted(() => {
  void loadReferenceVoices();
  void loadDataDirSettings();
});
</script>

<template>
  <section class="min-h-0 xl:h-full xl:overflow-hidden">
    <article class="min-h-0 xl:h-full xl:overflow-y-auto xl:pr-2">
      <div class="mx-auto w-full pb-8" :class="currentTab === 'tts' ? 'max-w-6xl' : 'max-w-3xl'">
        <div class="flex items-center gap-2">
          <h3 class="text-xl font-semibold tracking-tight">
            {{ activeSection.title }}
          </h3>
          <button
            v-if="currentTab === 'app' || currentTab === 'tts'"
            type="button"
            class="mt-0.5 flex size-8 items-center justify-center rounded-md border border-border/70 bg-background text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
            :aria-label="currentTab === 'app' ? t('settings.appSettingsHelp') : t('settings.ttsSettingsHelp')"
            @click="currentTab === 'app' ? openAppHelpDialog() : openTtsHelpDialog()"
          >
            <BadgeQuestionMark :size="16" />
          </button>
        </div>
        <div class="mt-5">
          <SettingsAppPanel
            v-if="currentTab === 'app'"
            v-model:data-dir-draft="dataDirDraft"
            :app-settings="appSettingsStore.appSettings"
            :app-settings-errors="appSettingsErrors"
            :completion-sound-options="completionSoundOptions"
            :data-dir-current="dataDirCurrent"
            :data-dir-config-path="dataDirConfigPath"
            :data-dir-dirty="dataDirDirty"
            :data-dir-message="dataDirMessage"
            :data-dir-saving="dataDirSaving"
            :maintenance-busy="maintenanceBusy"
            :orphan-media-result="orphanMediaResult"
            :format-bytes="formatBytes"
            @open-data-dir="openCurrentDataDir"
            @pick-data-dir="pickDataDir"
            @save-data-dir="saveDataDir"
            @update-app-setting="appSettingsStore.updateAppSettings($event)"
            @preview-completion-sound="previewCompletionSound"
            @update-document-v2-projects="updateDocumentV2Projects"
            @rebuild-all-segments="rebuildAllSegments"
            @regenerate-all-metadata="regenerateAllMetadata"
            @scan-orphan-generated-media="scanOrphanGeneratedMedia"
            @cleanup-orphan-generated-media="cleanupOrphanGeneratedMedia"
            @reset-generated-artifacts="resetGeneratedArtifacts"
          />

          <SettingsTtsPanel
            v-else-if="currentTab === 'tts'"
            v-model:selected-sample-voice="selectedSampleVoice"
            v-model:sample-text="sampleText"
            :tts-settings-draft="ttsSettingsDraft"
            :tts-settings-dirty="ttsSettingsDirty"
            :tts-settings-message="ttsSettingsMessage"
            :reference-voices="referenceVoices"
            :sample-generating="sampleGenerating"
            :sample-message="sampleMessage"
            :sample-result="sampleResult"
            :sample-audio-source="sampleAudioSource"
            @reset-tts-settings-draft="resetTtsSettingsDraft"
            @save-tts-settings="saveTtsSettings"
            @select-tts-model="changeTtsModel"
            @update-tts-number-setting="updateTtsNumberSetting"
            @update-tts-optional-number-setting="updateTtsOptionalNumberSetting"
            @update-tts-select-setting="updateTtsSelectSetting"
            @set-random-sample-seed="setRandomSampleSeed"
            @generate-tts-sample="generateTtsSample"
          />

          <SettingsVoiceLibraryPanel
            v-else-if="currentTab === 'voice'"
            :app-settings="appSettingsStore.appSettings"
            @update-app-setting="appSettingsStore.updateAppSettings($event)"
          />

        </div>
      </div>
    </article>
  </section>

  <HelpDialog
    :open="appHelpDialogOpen"
    :title="t('settings.appSettingsHelp')"
    :sections="appHelpSections"
    @close="closeAppHelpDialog"
  />

  <HelpDialog
    :open="ttsHelpDialogOpen"
    :title="t('settings.ttsSettingsHelp')"
    :sections="ttsHelpSections"
    @close="closeTtsHelpDialog"
  />
</template>
