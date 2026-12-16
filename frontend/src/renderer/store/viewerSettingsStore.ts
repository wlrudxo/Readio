import { t } from "../i18n";
import { getListeningRecord, loadListeningState, saveListeningRecord } from "../lib/listeningState";
import { nextTick, watch } from "vue";
import { defineStore } from "pinia";
import { ref } from "vue";

import {
  cloneViewerSettings,
  defaultViewerSettings,
  type ViewerSettings,
} from "../types/viewerSettings";
import { getAppConfig, patchAppConfig } from "../lib/api";

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

function normalizeViewerSettings(raw?: Partial<ViewerSettings> | null): ViewerSettings {
  return {
    fontFamily:
      raw?.fontFamily === "noto-sans-jp" ||
      raw?.fontFamily === "noto-serif-jp" ||
      raw?.fontFamily === "yu-gothic" ||
      raw?.fontFamily === "yu-mincho" ||
      raw?.fontFamily === "meiryo" ||
      raw?.fontFamily === "biz-udgothic" ||
      raw?.fontFamily === "default"
        ? raw.fontFamily
        : defaultViewerSettings.fontFamily,
    ttsSegmentsEnabled: raw?.ttsSegmentsEnabled ?? defaultViewerSettings.ttsSegmentsEnabled,
    segmentStatusEnabled: raw?.segmentStatusEnabled ?? defaultViewerSettings.segmentStatusEnabled,
    followPlaybackSegment: raw?.followPlaybackSegment ?? defaultViewerSettings.followPlaybackSegment,
    theme:
      raw?.theme === "warm" || raw?.theme === "dark" || raw?.theme === "paper"
        ? raw.theme
        : defaultViewerSettings.theme,
    fontScale: clamp(Number(raw?.fontScale ?? defaultViewerSettings.fontScale), 75, 160),
    lineHeight: clamp(Number(raw?.lineHeight ?? defaultViewerSettings.lineHeight), 1.2, 2.4),
    contentMaxWidth: clamp(
      Number(raw?.contentMaxWidth ?? defaultViewerSettings.contentMaxWidth),
      560,
      1600,
    ),
    paragraphSpacing: clamp(
      Number(raw?.paragraphSpacing ?? defaultViewerSettings.paragraphSpacing),
      0,
      32,
    ),
    ignoreBookStyles: raw?.ignoreBookStyles ?? defaultViewerSettings.ignoreBookStyles,
    justifyText: raw?.justifyText ?? defaultViewerSettings.justifyText,
    showTocChapterTitles: raw?.showTocChapterTitles ?? defaultViewerSettings.showTocChapterTitles,
  };
}

export const useViewerSettingsStore = defineStore("viewer-settings", () => {
  const viewerSettings = ref<ViewerSettings>(cloneViewerSettings(defaultViewerSettings));
  const viewerSettingsHydrated = ref(false);
  const viewerSettingsLoadError = ref("");
  const viewerSettingsPersistError = ref("");
  let applyingRemoteSettings = false;
  let contextBookId = "";
  let defaults = cloneViewerSettings(defaultViewerSettings);
  let loadingDefaults: Promise<void> | null = null;
  let persistTimer: ReturnType<typeof window.setTimeout> | null = null;

  async function persistViewerSettings(value: ViewerSettings) {
    try {
      await patchAppConfig({ viewer_settings: value });
      viewerSettingsPersistError.value = "";
    } catch (error) {
      console.error(error);
      viewerSettingsPersistError.value = error instanceof Error ? error.message : t("viewerSettings.couldNotSaveReaderSettings");
    }
  }

  function loadViewerSettings() {
    if (loadingDefaults) return loadingDefaults;
    loadingDefaults = (async () => {
      try {
        const config = await getAppConfig();
        defaults = normalizeViewerSettings(config.viewer_settings as Partial<ViewerSettings>);
        if (!contextBookId) {
          applyingRemoteSettings = true;
          viewerSettings.value = cloneViewerSettings(defaults);
          await nextTick();
          applyingRemoteSettings = false;
        }
        viewerSettingsLoadError.value = "";
      } catch (error) {
        viewerSettingsLoadError.value = error instanceof Error ? error.message : String(error);
      } finally { viewerSettingsHydrated.value = true; }
    })();
    return loadingDefaults;
  }

  async function setBookContext(bookId: string) {
    contextBookId = bookId;
    await loadViewerSettings();
    await loadListeningState(bookId, true);
    if (contextBookId !== bookId) return;
    applyingRemoteSettings = true;
    viewerSettings.value = normalizeViewerSettings(getListeningRecord<ViewerSettings>(bookId, "settings/viewer") ?? defaults);
    await nextTick();
    applyingRemoteSettings = false;
  }

  function updateViewerSettings(patch: Partial<ViewerSettings>) {
    viewerSettings.value = normalizeViewerSettings({
      ...viewerSettings.value,
      ...patch,
    });
  }

  function resetViewerSettings() {
    viewerSettings.value = cloneViewerSettings(defaultViewerSettings);
  }

  watch(
    viewerSettings,
    (value) => {
      if (applyingRemoteSettings || !viewerSettingsHydrated.value) {
        return;
      }
      if (persistTimer) {
        window.clearTimeout(persistTimer);
      }
      if (contextBookId) {
        void saveListeningRecord(contextBookId, "settings/viewer", cloneViewerSettings(value));
      } else {
        persistTimer = window.setTimeout(() => { void persistViewerSettings(value); }, 150);
      }
    },
    { deep: true },
  );

  return {
    viewerSettings,
    viewerSettingsHydrated,
    viewerSettingsLoadError,
    viewerSettingsPersistError,
    loadViewerSettings,
    setBookContext,
    updateViewerSettings,
    resetViewerSettings,
  };
});
