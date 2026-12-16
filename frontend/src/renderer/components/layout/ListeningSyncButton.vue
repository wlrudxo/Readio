<script setup lang="ts">
import { t } from "../../i18n";
import { RefreshCw } from "lucide-vue-next";
import { listeningSaveError, syncError, syncListeningState, syncStatus } from "../../lib/listeningState";
</script>

<template>
  <button
    type="button"
    class="flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-[11px] text-muted-foreground hover:bg-card/70"
    :class="{ 'text-destructive': listeningSaveError || syncStatus === 'error' }"
    :disabled="syncStatus === 'syncing'"
    :title="listeningSaveError || syncError || t('listeningSyncButton.syncListeningProgressShowsTheState')"
    @click="syncListeningState()"
  >
    <RefreshCw :size="13" :class="{ 'animate-spin': syncStatus === 'syncing' }" />
    {{ listeningSaveError ? t("listeningSyncButton.saveError") : syncStatus === 'syncing' ? t("listeningSyncButton.syncing") : syncStatus === 'error' ? t("listeningSyncButton.syncError") : syncStatus === 'synced' ? t("listeningSyncButton.synced") : t("listeningSyncButton.sync") }}
  </button>
</template>
