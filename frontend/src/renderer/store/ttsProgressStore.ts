import { t } from "../i18n";
import { computed, ref } from "vue";
import { defineStore } from "pinia";
import { playCompletionSound } from "../lib/completionSound";
import { useAppSettingsStore } from "./appSettingsStore";

export type TtsProgressJobStatus = "running" | "success" | "cancelled" | "error";

export type TtsProgressJob = {
  id: string;
  title: string;
  detail: string;
  total: number;
  completed: number;
  status: TtsProgressJobStatus;
  cancelEndpoint?: string;
  cancelling?: boolean;
};

type StartJobInput = {
  title: string;
  detail?: string;
  total?: number;
};

type UpdateJobInput = {
  title?: string;
  detail?: string;
  total?: number;
  completed?: number;
  cancelEndpoint?: string;
  cancelling?: boolean;
};

const DISMISS_DELAY_MS = 1800;

function clampProgress(value: number, total: number) {
  return Math.min(Math.max(0, Math.round(value)), Math.max(1, Math.round(total)));
}

export const useTtsProgressStore = defineStore("tts-progress", () => {
  const appSettingsStore = useAppSettingsStore();
  const jobs = ref<TtsProgressJob[]>([]);
  const dismissTimers = new Map<string, number>();

  const activeJobs = computed(() => jobs.value);

  function clearDismissTimer(id: string) {
    const timerId = dismissTimers.get(id);
    if (timerId !== undefined) {
      window.clearTimeout(timerId);
    }
    dismissTimers.delete(id);
  }

  function dismissJob(id: string) {
    clearDismissTimer(id);
    jobs.value = jobs.value.filter((job) => job.id !== id);
  }

  function scheduleDismiss(id: string) {
    clearDismissTimer(id);
    const timerId = window.setTimeout(() => {
      dismissJob(id);
    }, DISMISS_DELAY_MS);
    dismissTimers.set(id, timerId);
  }

  function startJob(input: StartJobInput) {
    const total = Math.max(1, Math.round(Number(input.total ?? 1)));
    const job: TtsProgressJob = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      title: input.title,
      detail: input.detail ?? t("segments.preparingGeneration"),
      total,
      completed: 0,
      status: "running",
    };
    jobs.value = [...jobs.value, job];
    return job.id;
  }

  function updateJob(id: string, input: UpdateJobInput) {
    jobs.value = jobs.value.map((job) => {
      if (job.id !== id || job.status !== "running") return job;
      const total = Math.max(1, Math.round(Number(input.total ?? job.total)));
      return {
        ...job,
        title: input.title ?? job.title,
        detail: input.detail ?? job.detail,
        total,
        completed: input.completed === undefined ? job.completed : clampProgress(input.completed, total),
        cancelEndpoint: input.cancelEndpoint ?? job.cancelEndpoint,
        cancelling: input.cancelling ?? job.cancelling,
      };
    });
  }

  function markCancelling(id: string, detail = t("ttsProgress.requestingStop")) {
    updateJob(id, { detail, cancelling: true });
  }

  function finishJob(id: string, detail = t("ttsProgress.generationComplete")) {
    jobs.value = jobs.value.map((job) =>
      job.id === id
        ? {
            ...job,
            detail,
            completed: job.total,
            status: "success",
          }
        : job,
    );
    if (appSettingsStore.appSettings.completionSoundEnabled) {
      playCompletionSound(appSettingsStore.appSettings.completionSoundId);
    }
    scheduleDismiss(id);
  }

  function cancelJob(id: string, completed: number) {
    jobs.value = jobs.value.map((job) =>
      job.id === id
        ? { ...job, status: "cancelled", completed, detail: t("ttsProgress.stoppedSegmentsApplied", completed) }
        : job,
    );
    scheduleDismiss(id);
  }

  function failJob(id: string, detail = t("ttsStreamJob.generationFailed")) {
    jobs.value = jobs.value.map((job) =>
      job.id === id
        ? {
            ...job,
            detail,
            status: "error",
          }
        : job,
    );
    scheduleDismiss(id);
  }

  return {
    activeJobs,
    cancelJob,
    dismissJob,
    failJob,
    finishJob,
    markCancelling,
    startJob,
    updateJob,
  };
});
