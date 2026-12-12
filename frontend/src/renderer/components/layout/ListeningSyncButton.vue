<script setup lang="ts">
import { RefreshCw } from "lucide-vue-next";
import { listeningSaveError, syncError, syncListeningState, syncStatus } from "../../lib/listeningState";
</script>

<template>
  <button
    type="button"
    class="flex shrink-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-[11px] text-muted-foreground hover:bg-card/70"
    :class="{ 'text-destructive': listeningSaveError || syncStatus === 'error' }"
    :disabled="syncStatus === 'syncing'"
    :title="listeningSaveError || syncError || '감상 상태 동기화. Google Drive 폴더 반영 상태이며, 다른 기기 전송은 Google Drive 앱이 처리합니다.'"
    @click="syncListeningState()"
  >
    <RefreshCw :size="13" :class="{ 'animate-spin': syncStatus === 'syncing' }" />
    {{ listeningSaveError ? '저장 오류' : syncStatus === 'syncing' ? '동기화 중' : syncStatus === 'error' ? '동기화 오류' : syncStatus === 'synced' ? '동기화됨' : '동기화' }}
  </button>
</template>
