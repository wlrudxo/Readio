<script setup lang="ts">
import { t } from "../../i18n";
import type { AppSettings } from "../../store/appSettingsStore";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsRow from "./SettingsRow.vue";
import SettingsSwitch from "./SettingsSwitch.vue";

defineProps<{ appSettings: AppSettings }>();
const emit = defineEmits<{ updateAppSetting: [patch: Partial<AppSettings>] }>();
</script>

<template>
  <SettingsGroup :title="t('settingsVoiceLibraryPanel.loadAudio')">
    <SettingsRow
      :label="t('settingsVoiceLibraryPanel.trimExtremeClipsAbove120S')"
      :hint="t('settingsVoiceLibraryPanel.removeClips30SLongestFirst')"
    >
      <SettingsSwitch
        :label="t('settingsVoiceLibraryPanel.trimExtremeClipsAbove120S')"
        :model-value="appSettings.voiceImportFilterExtremeDurations"
        @update:model-value="emit('updateAppSetting', { voiceImportFilterExtremeDurations: $event })"
      />
    </SettingsRow>
  </SettingsGroup>
</template>
