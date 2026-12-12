<script setup lang="ts">
import ViewerSettingsPanel from "./ViewerSettingsPanel.vue";
import { type ViewerSettings } from "../../types/viewerSettings";

defineProps<{
  settings: ViewerSettings;
  canProduce: boolean;
  settingsErrors?: string[];
}>();

defineEmits<{
  "update-settings": [patch: Partial<ViewerSettings>];
  "reset-settings": [];
}>();
</script>

<template>
  <ViewerSettingsPanel
    :settings="settings"
    :can-produce="canProduce"
    :settings-errors="settingsErrors"
    @update-settings="$emit('update-settings', $event)"
    @reset-settings="$emit('reset-settings')"
  />
</template>
