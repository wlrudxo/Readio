import { t } from "../i18n";
import sharedTtsDefaults from "../../../../shared/tts_defaults.json";
import { nextTick, watch } from "vue";
import { defineStore } from "pinia";
import { ref } from "vue";

import { getAppConfig, patchAppConfig } from "../lib/api";
import { getTtsModel } from "../lib/ttsModels";

type TtsPrecisionMode = "bf16";
export type TtsCfgGuidanceMode = "independent" | "alternating";
export type CompletionSoundId =
  | "windows-notify-system-generic"
  | "windows-notify-calendar"
  | "windows-background"
  | "windows-ding";

export type CompletionSoundOption = {
  id: CompletionSoundId;
  label: string;
  path: string;
};

export const completionSoundOptions: CompletionSoundOption[] = [
  {
    id: "windows-notify-system-generic",
    label: "Windows Notify System Generic",
    path: "C:/Windows/Media/Windows Notify System Generic.wav",
  },
  {
    id: "windows-notify-calendar",
    label: "Windows Notify Calendar",
    path: "C:/Windows/Media/Windows Notify Calendar.wav",
  },
  {
    id: "windows-background",
    label: "Windows Background",
    path: "C:/Windows/Media/Windows Background.wav",
  },
  {
    id: "windows-ding",
    label: "Windows Ding",
    path: "C:/Windows/Media/Windows Ding.wav",
  },
];

export type TtsAppSettings = {
  checkpoint: string;
  modelSteps: Record<string, number>;
  numSteps: number;
  precisionMode: TtsPrecisionMode;
  irodoriWorkerCount: number;
  sameSpeakerPauseMs: number;
  paragraphBreakPauseMs: number;
  speakerChangePauseMs: number;
  seedBase: number;
  maxRefSeconds: number;
  refNormalizeDb: number;
  cfgGuidanceMode: TtsCfgGuidanceMode;
  cfgScaleSpeaker: number;
  truncationFactor: number | null;
  rescaleK: number | null;
  rescaleSigma: number | null;
};

export type AppSettings = {
  hideVisualAssets: boolean;
  /** Library card progress bar: always shown, or only while hovering the card. */
  libraryProgressAlwaysVisible: boolean;
  completionSoundEnabled: boolean;
  completionSoundId: CompletionSoundId;
  ttsSampleVoice: string;
  voiceImportFilterExtremeDurations: boolean;
  tts: TtsAppSettings;
};

export const defaultTtsAppSettings: TtsAppSettings = {
  ...sharedTtsDefaults,
  modelSteps: {},
  precisionMode: sharedTtsDefaults.precisionMode as TtsPrecisionMode,
  cfgGuidanceMode: sharedTtsDefaults.cfgGuidanceMode as TtsCfgGuidanceMode,
};

const defaultAppSettings: AppSettings = {
  hideVisualAssets: false,
  libraryProgressAlwaysVisible: true,
  completionSoundEnabled: false,
  completionSoundId: "windows-notify-system-generic",
  ttsSampleVoice: "",
  voiceImportFilterExtremeDurations: false,
  tts: defaultTtsAppSettings,
};

function clampNumber(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

function clampOptionalNumber(value: unknown, min: number, max: number) {
  if (value === null || value === undefined || value === "") return null;
  const numericValue = Number(value);
  if (!Number.isFinite(numericValue)) return null;
  return clampNumber(numericValue, min, max);
}

function normalizeTtsSettings(raw?: Partial<TtsAppSettings> | null): TtsAppSettings {
  const checkpoint = raw?.checkpoint ?? defaultTtsAppSettings.checkpoint;
  const model = getTtsModel(checkpoint);
  const cfgGuidanceMode = raw?.cfgGuidanceMode;
  return {
    checkpoint,
    modelSteps: { ...raw?.modelSteps },
    numSteps: clampNumber(
      Number.isFinite(Number(raw?.numSteps)) ? Math.round(Number(raw?.numSteps)) : model.defaultSteps,
      1,
      100,
    ),
    precisionMode: defaultTtsAppSettings.precisionMode,
    irodoriWorkerCount: clampNumber(
      Number.isFinite(Number(raw?.irodoriWorkerCount))
        ? Math.round(Number(raw?.irodoriWorkerCount))
        : defaultTtsAppSettings.irodoriWorkerCount,
      1,
      4,
    ),
    sameSpeakerPauseMs: clampNumber(
      Number.isFinite(Number(raw?.sameSpeakerPauseMs))
        ? Math.round(Number(raw?.sameSpeakerPauseMs))
        : defaultTtsAppSettings.sameSpeakerPauseMs,
      0,
      10000,
    ),
    paragraphBreakPauseMs: clampNumber(
      Number.isFinite(Number(raw?.paragraphBreakPauseMs))
        ? Math.round(Number(raw?.paragraphBreakPauseMs))
        : defaultTtsAppSettings.paragraphBreakPauseMs,
      0,
      10000,
    ),
    speakerChangePauseMs: clampNumber(
      Number.isFinite(Number(raw?.speakerChangePauseMs))
        ? Math.round(Number(raw?.speakerChangePauseMs))
        : defaultTtsAppSettings.speakerChangePauseMs,
      0,
      10000,
    ),
    seedBase: Number.isFinite(Number(raw?.seedBase))
      ? Math.round(Number(raw?.seedBase))
      : defaultTtsAppSettings.seedBase,
    maxRefSeconds: clampNumber(
      Number.isFinite(Number(raw?.maxRefSeconds)) ? Number(raw?.maxRefSeconds) : defaultTtsAppSettings.maxRefSeconds,
      1,
      120,
    ),
    refNormalizeDb: clampNumber(
      Number.isFinite(Number(raw?.refNormalizeDb))
        ? Number(raw?.refNormalizeDb)
        : defaultTtsAppSettings.refNormalizeDb,
      -60,
      0,
    ),
    cfgGuidanceMode:
      cfgGuidanceMode === "independent" || cfgGuidanceMode === "alternating"
        ? cfgGuidanceMode
        : defaultTtsAppSettings.cfgGuidanceMode,
    cfgScaleSpeaker: clampNumber(
      Number.isFinite(Number(raw?.cfgScaleSpeaker))
        ? Number(raw?.cfgScaleSpeaker)
        : defaultTtsAppSettings.cfgScaleSpeaker,
      0,
      20,
    ),
    truncationFactor: clampOptionalNumber(raw?.truncationFactor, 0.01, 2),
    rescaleK: clampOptionalNumber(raw?.rescaleK, 0.01, 10),
    rescaleSigma: clampOptionalNumber(raw?.rescaleSigma, 0.01, 20),
  };
}

function normalizeAppSettings(raw?: Partial<AppSettings> | null): AppSettings {
  const completionSoundId = raw?.completionSoundId;
  const normalizedCompletionSoundId =
    completionSoundId && completionSoundOptions.some((item) => item.id === completionSoundId)
      ? completionSoundId
      : defaultAppSettings.completionSoundId;
  return {
    hideVisualAssets: raw?.hideVisualAssets ?? defaultAppSettings.hideVisualAssets,
    libraryProgressAlwaysVisible: raw?.libraryProgressAlwaysVisible ?? defaultAppSettings.libraryProgressAlwaysVisible,
    completionSoundEnabled: raw?.completionSoundEnabled ?? defaultAppSettings.completionSoundEnabled,
    completionSoundId: normalizedCompletionSoundId,
    ttsSampleVoice: typeof raw?.ttsSampleVoice === "string" ? raw.ttsSampleVoice : defaultAppSettings.ttsSampleVoice,
    voiceImportFilterExtremeDurations:
      raw?.voiceImportFilterExtremeDurations ?? defaultAppSettings.voiceImportFilterExtremeDurations,
    tts: normalizeTtsSettings(raw?.tts),
  };
}

export const useAppSettingsStore = defineStore("app-settings", () => {
  const appSettings = ref<AppSettings>(normalizeAppSettings(defaultAppSettings));
  const appSettingsHydrated = ref(false);
  const appSettingsLoadError = ref("");
  const appSettingsPersistError = ref("");
  let applyingRemoteSettings = false;
  let persistTimer: ReturnType<typeof window.setTimeout> | null = null;

  async function persistAppSettings(value: AppSettings) {
    try {
      await patchAppConfig({ app_settings: value });
      appSettingsPersistError.value = "";
    } catch (error) {
      console.error(error);
      appSettingsPersistError.value = error instanceof Error ? error.message : t("api.couldNotSaveAppSettings");
    }
  }

  async function loadAppSettings() {
    try {
      const config = await getAppConfig();
      applyingRemoteSettings = true;
      appSettings.value = normalizeAppSettings(config.app_settings as Partial<AppSettings>);
      await nextTick();
      appSettingsLoadError.value = "";
    } catch (error) {
      console.error(error);
      appSettingsLoadError.value = error instanceof Error ? error.message : t("api.couldNotLoadAppSettings");
    } finally {
      applyingRemoteSettings = false;
      appSettingsHydrated.value = true;
    }
  }

  function updateAppSettings(patch: Partial<AppSettings>) {
    appSettings.value = normalizeAppSettings({
      ...appSettings.value,
      ...patch,
    });
  }

  function resetAppSettings() {
    appSettings.value = normalizeAppSettings(defaultAppSettings);
  }

  function updateTtsSettings(patch: Partial<TtsAppSettings>) {
    appSettings.value = normalizeAppSettings({
      ...appSettings.value,
      tts: {
        ...appSettings.value.tts,
        ...patch,
      },
    });
  }

  function resetTtsSettings() {
    updateTtsSettings(defaultTtsAppSettings);
  }

  watch(
    appSettings,
    (value) => {
      if (applyingRemoteSettings || !appSettingsHydrated.value) {
        return;
      }
      if (persistTimer) {
        window.clearTimeout(persistTimer);
      }
      persistTimer = window.setTimeout(() => {
        void persistAppSettings(value);
      }, 150);
    },
    { deep: true },
  );

  return {
    appSettings,
    appSettingsHydrated,
    appSettingsLoadError,
    appSettingsPersistError,
    loadAppSettings,
    updateAppSettings,
    updateTtsSettings,
    resetTtsSettings,
    resetAppSettings,
  };
});
