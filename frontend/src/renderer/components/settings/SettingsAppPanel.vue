<script setup lang="ts">
import { t, language, languages } from "../../i18n";
import { FolderOpen, Play } from "lucide-vue-next";
import { storeToRefs } from "pinia";

import type { AppSettings, CompletionSoundId, CompletionSoundOption } from "../../store/appSettingsStore";
import { APP_THEMES, useUiStore } from "../../store/uiStore";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsRow from "./SettingsRow.vue";
import SettingsSwitch from "./SettingsSwitch.vue";
import type { MaintenanceResult } from "./settingsTypes";

defineProps<{
  appSettings: AppSettings;
  appSettingsErrors: string[];
  completionSoundOptions: CompletionSoundOption[];
  dataDirCurrent: string;
  dataDirDraft: string;
  dataDirConfigPath: string;
  dataDirDirty: boolean;
  dataDirMessage: string;
  dataDirSaving: boolean;
  maintenanceBusy: "update" | "reset" | "rebuild" | "metadata" | "orphan-scan" | "orphan-cleanup" | null;
  orphanMediaResult: MaintenanceResult | null;
  formatBytes: (value: number | null | undefined) => string;
}>();

const emit = defineEmits<{
  "update:dataDirDraft": [value: string];
  openDataDir: [];
  pickDataDir: [];
  saveDataDir: [];
  updateAppSetting: [patch: Partial<AppSettings>];
  previewCompletionSound: [];
  updateDocumentV2Projects: [];
  rebuildAllSegments: [];
  regenerateAllMetadata: [];
  scanOrphanGeneratedMedia: [];
  cleanupOrphanGeneratedMedia: [];
  resetGeneratedArtifacts: [];
}>();

const uiStore = useUiStore();
const { appTheme } = storeToRefs(uiStore);

const buttonClass = "h-8 rounded-md border border-border/70 px-3 text-xs font-semibold text-foreground transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50";
const dangerButtonClass = "h-8 rounded-md border border-destructive/45 px-3 text-xs font-semibold text-destructive transition-colors hover:bg-destructive-soft disabled:cursor-not-allowed disabled:opacity-50";
</script>

<template>
  <div class="space-y-6">
    <div
      v-if="appSettingsErrors.length > 0"
      class="rounded-lg border border-destructive/30 bg-destructive-soft px-4 py-3 text-sm text-destructive"
    >
      <p v-for="message in appSettingsErrors" :key="message">{{ message }}</p>
    </div>

    <SettingsGroup :title="t('settingsAppPanel.display')">
      <SettingsRow :label="t('app.language')">
        <select v-model="language" :aria-label="t('app.language')" class="h-8 rounded-md border border-border bg-background px-2 text-sm">
          <option value="system">{{ t("app.useSystemLanguage") }}</option>
          <option v-for="(name, id) in languages" :key="id" :value="id">{{ name }}</option>
        </select>
      </SettingsRow>
      <SettingsRow :label="t('settingsAppPanel.theme')">
        <div class="inline-flex rounded-md border border-border/70 bg-background p-0.5">
          <button
            v-for="theme in APP_THEMES"
            :key="theme.id"
            type="button"
            class="h-7 rounded px-3 text-xs font-semibold transition-colors"
            :class="appTheme === theme.id ? 'bg-primary text-primary-foreground' : 'text-soft-foreground hover:bg-accent'"
            :title="theme.description"
            @click="uiStore.setAppTheme(theme.id)"
          >
            {{ theme.label }}
          </button>
        </div>
      </SettingsRow>
      <SettingsRow :label="t('settingsAppPanel.hideArtwork')" :hint="t('settingsAppPanel.hideCoversAndInlineImages')">
        <SettingsSwitch
          :label="t('settingsAppPanel.hideArtwork')"
          :model-value="appSettings.hideVisualAssets"
          @update:model-value="emit('updateAppSetting', { hideVisualAssets: $event })"
        />
      </SettingsRow>
      <SettingsRow :label="t('settingsAppPanel.alwaysShowLibraryProgress')" :hint="t('settingsAppPanel.whenOffHoverOverACard')">
        <SettingsSwitch
          :label="t('settingsAppPanel.alwaysShowLibraryProgress')"
          :model-value="appSettings.libraryProgressAlwaysVisible"
          @update:model-value="emit('updateAppSetting', { libraryProgressAlwaysVisible: $event })"
        />
      </SettingsRow>
    </SettingsGroup>

    <SettingsGroup :title="t('settingsAppPanel.notifications')">
      <SettingsRow :label="t('settingsAppPanel.generationCompleteSound')">
        <template v-if="appSettings.completionSoundEnabled">
          <select
            class="h-8 w-56 rounded-md border border-input bg-background px-2 text-xs"
            :value="appSettings.completionSoundId"
            @change="emit('updateAppSetting', { completionSoundId: ($event.target as HTMLSelectElement).value as CompletionSoundId })"
          >
            <option v-for="sound in completionSoundOptions" :key="sound.id" :value="sound.id">{{ sound.label }}</option>
          </select>
          <button type="button" :class="buttonClass" :title="t('settingsAppPanel.preview')" :aria-label="t('settingsAppPanel.preview')" @click="emit('previewCompletionSound')">
            <Play :size="13" />
          </button>
        </template>
        <SettingsSwitch
          :label="t('settingsAppPanel.generationCompleteSound')"
          :model-value="appSettings.completionSoundEnabled"
          @update:model-value="emit('updateAppSetting', { completionSoundEnabled: $event })"
        />
      </SettingsRow>
    </SettingsGroup>

    <SettingsGroup :title="t('settingsAppPanel.dataFolder')">
      <div class="space-y-2 px-4 py-3">
        <div class="flex gap-2">
          <input
            :value="dataDirDraft"
            type="text"
            class="h-8 min-w-0 flex-1 rounded-md border border-input bg-background px-2.5 font-mono text-xs"
            :placeholder="t('settingsAppPanel.dataFolderPath')"
            :title="dataDirConfigPath ? t('settingsAppPanel.localConfig', dataDirConfigPath) : undefined"
            @input="emit('update:dataDirDraft', ($event.target as HTMLInputElement).value)"
          >
          <button type="button" :class="buttonClass" :title="t('settingsAppPanel.openInExplorer')" :aria-label="t('settingsAppPanel.openInExplorer')" @click="emit('openDataDir')">
            <FolderOpen :size="14" />
          </button>
          <button type="button" :class="buttonClass" @click="emit('pickDataDir')">{{ t("libraryFolderDialog.change") }}</button>
          <button
            type="button"
            class="h-8 rounded-md bg-primary px-3 text-xs font-semibold text-primary-foreground transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40"
            :disabled="dataDirSaving || !dataDirDirty"
            @click="emit('saveDataDir')"
          >
            {{ dataDirSaving ? t("settingsAppPanel.saving") : t("libraryBookNotes.save") }}
          </button>
        </div>
        <p v-if="dataDirDirty" class="text-xs text-muted-foreground">
          {{ t("settingsAppPanel.inUse") }} <span class="font-mono">{{ dataDirCurrent || "-" }}</span>
        </p>
        <p v-if="dataDirMessage" class="text-xs text-foreground">{{ dataDirMessage }}</p>
      </div>
    </SettingsGroup>

    <SettingsGroup :title="t('settingsAppPanel.maintenance')">
      <SettingsRow :label="t('settingsAppPanel.updateAllProjects')" :hint="t('settingsAppPanel.onlyUpgradeOutdatedDocumentFiles')">
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('updateDocumentV2Projects')">
          {{ maintenanceBusy === "update" ? t("settingsAppPanel.updating") : t("settingsAppPanel.run") }}
        </button>
      </SettingsRow>
      <SettingsRow :label="t('settingsAppPanel.rebuildAllSegments')" :hint="t('settingsAppPanel.keepsLabelsAndExistingAudio')">
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('rebuildAllSegments')">
          {{ maintenanceBusy === "rebuild" ? t("settingsAppPanel.rebuilding") : t("settingsAppPanel.run") }}
        </button>
      </SettingsRow>
      <SettingsRow :label="t('settingsAppPanel.refreshAllMetadata')" :hint="t('settingsAppPanel.fetchISBNsImprintsAndVolumeNumbers')">
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('regenerateAllMetadata')">
          {{ maintenanceBusy === "metadata" ? t("settingsAppPanel.lookingUp") : t("settingsAppPanel.run") }}
        </button>
      </SettingsRow>
      <SettingsRow :label="t('settingsAppPanel.cleanUpUnlinkedMedia')" :hint="t('settingsAppPanel.findGeneratedAudioAndExportsWith')">
        <template #below>
          <p v-if="orphanMediaResult" class="mt-1 text-xs tabular-nums text-soft-foreground">
            {{ t("settingsAppPanel.cleanupSummary", orphanMediaResult.orphan_count ?? 0, formatBytes(orphanMediaResult.size_bytes), orphanMediaResult.affected_book_count ?? 0) }}
          </p>
        </template>
        <button type="button" :class="buttonClass" :disabled="maintenanceBusy !== null" @click="emit('scanOrphanGeneratedMedia')">
          {{ maintenanceBusy === "orphan-scan" ? t("settingsAppPanel.scanning") : t("settingsAppPanel.scan") }}
        </button>
        <button type="button" :class="dangerButtonClass" :disabled="maintenanceBusy !== null" @click="emit('cleanupOrphanGeneratedMedia')">
          {{ maintenanceBusy === "orphan-cleanup" ? t("settingsAppPanel.cleaning") : t("settingsAppPanel.cleanUp") }}
        </button>
      </SettingsRow>
      <SettingsRow :label="t('settingsAppPanel.resetAllOutputs')" :hint="t('settingsAppPanel.deleteGeneratedAudioTimelinesAndLabels')" tone="danger">
        <button type="button" :class="dangerButtonClass" :disabled="maintenanceBusy !== null" @click="emit('resetGeneratedArtifacts')">
          {{ maintenanceBusy === "reset" ? t("settingsAppPanel.resetting") : t("settingsAppPanel.reset") }}
        </button>
      </SettingsRow>
    </SettingsGroup>
  </div>
</template>
