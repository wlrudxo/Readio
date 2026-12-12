<script setup lang="ts">
import type { AppSettings } from "../../store/appSettingsStore";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsRow from "./SettingsRow.vue";
import SettingsSwitch from "./SettingsSwitch.vue";

defineProps<{ appSettings: AppSettings }>();
const emit = defineEmits<{ updateAppSetting: [patch: Partial<AppSettings>] }>();
</script>

<template>
  <SettingsGroup title="음원 불러오기">
    <SettingsRow
      label="120초가 넘으면 극단 길이 클립 제외"
      hint="30초 이상 클립을 긴 순으로, 다음 2초 이하 클립을 짧은 순으로 빼되 합계 120초 밑으로는 줄이지 않습니다."
    >
      <SettingsSwitch
        label="120초가 넘으면 극단 길이 클립 제외"
        :model-value="appSettings.voiceImportFilterExtremeDurations"
        @update:model-value="emit('updateAppSetting', { voiceImportFilterExtremeDurations: $event })"
      />
    </SettingsRow>
  </SettingsGroup>
</template>
