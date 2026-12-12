<script setup lang="ts">
import { syncListeningState } from "./lib/listeningState";
import { onMounted } from "vue";

import ConfirmDialogHost from "./components/viewer/ConfirmDialogHost.vue";
import GlobalTtsProgressHost from "./components/layout/GlobalTtsProgressHost.vue";
import PositionConflictDialog from "./components/layout/PositionConflictDialog.vue";
import ToastHost from "./components/viewer/ToastHost.vue";
import TooltipHost from "./components/viewer/TooltipHost.vue";
import { useAppSettingsStore } from "./store/appSettingsStore";
import { usePlaybackStore } from "./store/playbackStore";
import { useViewerSettingsStore } from "./store/viewerSettingsStore";

const appSettingsStore = useAppSettingsStore();
const playbackStore = usePlaybackStore();
const viewerSettingsStore = useViewerSettingsStore();

onMounted(() => {
  void syncListeningState();
  void appSettingsStore.loadAppSettings();
  void playbackStore.loadPlayerSettings();
  void viewerSettingsStore.loadViewerSettings();
});
</script>

<template>
  <RouterView />
  <GlobalTtsProgressHost />
  <ToastHost />
  <ConfirmDialogHost />
  <PositionConflictDialog />
  <TooltipHost />
</template>
