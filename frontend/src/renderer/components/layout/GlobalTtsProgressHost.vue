<script setup lang="ts">
import { t } from "../../i18n";
import { storeToRefs } from "pinia";
import { useTtsProgressStore } from "../../store/ttsProgressStore";
import { apiUrl } from "../../lib/api";

const progressStore = useTtsProgressStore();
const { activeJobs } = storeToRefs(progressStore);

function progressPercent(completed: number, total: number) {
  return `${Math.round((Math.max(0, completed) / Math.max(1, total)) * 100)}%`;
}

async function cancelJob(jobId: string, cancelEndpoint?: string) {
  if (!cancelEndpoint) return;
  progressStore.markCancelling(jobId);
  try {
    const response = await fetch(apiUrl(cancelEndpoint), { method: "POST" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
  } catch {
    progressStore.updateJob(jobId, {
      detail: t("globalTtsProgressHost.stopRequestFailed"),
      cancelling: false,
    });
  }
}
</script>

<template>
  <div
    v-if="activeJobs.length > 0"
    class="pointer-events-none fixed left-1/2 top-3 z-[80] flex w-[min(44rem,calc(100vw-2rem))] -translate-x-1/2 flex-col gap-2"
  >
    <div
      v-for="job in activeJobs"
      :key="job.id"
      class="pointer-events-auto overflow-hidden rounded-xl border border-border/80 bg-background/95 shadow-lg backdrop-blur"
    >
      <div class="flex items-center justify-between gap-3 px-4 py-3">
        <div class="min-w-0">
          <p class="truncate text-sm font-semibold text-foreground">{{ job.title }}</p>
          <p class="mt-0.5 truncate text-xs text-muted-foreground">{{ job.detail }}</p>
        </div>
        <div class="flex shrink-0 items-center gap-3">
          <button
            v-if="job.status === 'running' && job.cancelEndpoint"
            type="button"
            class="rounded-md border border-border/80 px-2.5 py-1.5 text-xs font-semibold text-foreground transition-colors hover:bg-accent disabled:cursor-not-allowed disabled:opacity-60"
            :disabled="job.cancelling"
            @click="cancelJob(job.id, job.cancelEndpoint)"
          >
            {{ job.cancelling ? t("globalTtsProgressHost.stopping") : t("globalTtsProgressHost.stop") }}
          </button>
          <div class="text-xs font-semibold tabular-nums text-muted-foreground">
            {{ job.completed }} / {{ job.total }}
          </div>
        </div>
      </div>
      <div class="h-1.5 bg-muted">
        <div
          class="h-full transition-all duration-300"
          :class="{
            'bg-primary': job.status === 'running',
            'bg-success': job.status === 'success',
            'bg-muted-foreground': job.status === 'cancelled',
            'bg-destructive': job.status === 'error',
          }"
          :style="{ width: progressPercent(job.completed, job.total) }"
        />
      </div>
    </div>
  </div>
</template>
