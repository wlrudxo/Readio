import { t, translateMessage, type UiMessage } from "../i18n";
import { useTtsProgressStore } from "../store/ttsProgressStore";
import { apiUrl, extractApiError } from "./api";

export type TtsStreamEvent<T> =
  | { type: "job"; job_id?: string; cancel_endpoint?: string }
  | { type: "started"; total?: number }
  | { type: "phase"; phase?: string; cancellable?: boolean; ui?: UiMessage; message?: string; duration_sec?: number; total?: number }
  | { type: "progress"; current?: number; completed?: number; total?: number; segment_no?: number; ui?: UiMessage; message?: string }
  | { type: "complete"; result?: T }
  | { type: "error"; ui?: UiMessage; message?: string };

type RunTtsStreamJobOptions<T> = {
  endpoint: string;
  request: RequestInit;
  title: string;
  initialDetail?: string;
  total?: number;
  emptyBodyMessage?: string;
  errorPrefix?: string;
  errorMessage?: string;
  completeDetail?: string;
  progressDetail?: (event: Extract<TtsStreamEvent<T>, { type: "progress" }>) => string;
  onJob?: (job: { jobId?: string; cancelEndpoint?: string }) => void;
  onComplete?: (result: T | null) => void;
};

type RunTtsStreamJobResult<T> = {
  jobId: string;
  backendJobId: string;
  result: T;
  cancel: (completed: number) => void;
  fail: (detail?: string) => void;
  finish: (detail?: string) => void;
};

function resolveTtsPhaseLabel(event: Extract<TtsStreamEvent<unknown>, { type: "phase" }>) {
  if (event.ui) return translateMessage(event.ui);
  if (event.message) return event.message;
  if (event.phase === "model_loading") return t("ttsStreamJob.loadingModel");
  if (event.phase === "model_loaded") return t("ttsStreamJob.modelReady");
  if (event.phase === "reference_encoding") return t("ttsStreamJob.encodingReferenceVoice");
  if (event.phase === "synthesizing") return t("segments.synthesizingAudio");
  if (event.phase === "checkpoint_publishing") return t("ttsStreamJob.savingCheckpoint");
  if (event.phase === "checkpoint_published") return t("ttsStreamJob.checkpointSaved");
  if (event.phase === "cancel_checkpoint") return t("ttsStreamJob.stopping");
  return t("segments.preparingGeneration");
}

export async function runTtsStreamJob<T>(options: RunTtsStreamJobOptions<T>): Promise<RunTtsStreamJobResult<T>> {
  const ttsProgressStore = useTtsProgressStore();
  const fallbackTotal = Math.max(1, Math.round(Number(options.total ?? 1)));
  const progressJobId = ttsProgressStore.startJob({
    title: options.title,
    detail: options.initialDetail ?? t("segments.preparingGeneration"),
    total: fallbackTotal,
  });

  let finalPayload: T | null = null;
  let backendJobId = "";

  try {
    const response = await fetch(apiUrl(options.endpoint), options.request);
    if (!response.ok) {
      throw new Error(await extractApiError(response, `${options.errorPrefix ?? t("segments.ttsFailed")}: ${response.status}`));
    }
    if (!response.body) {
      throw new Error(options.emptyBodyMessage ?? t("app.noStream"));
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    function handleStreamLine(line: string) {
      const trimmed = line.trim();
      if (!trimmed) return;
      let event: TtsStreamEvent<T>;
      try {
        event = JSON.parse(trimmed) as TtsStreamEvent<T>;
      } catch (error) {
        throw new Error(`Invalid TTS stream event: ${error instanceof Error ? error.message : String(error)}`);
      }
      if (event.type === "job") {
        backendJobId = String(event.job_id ?? "").trim();
        options.onJob?.({
          jobId: backendJobId,
          cancelEndpoint: event.cancel_endpoint,
        });
        if (event.cancel_endpoint) {
          ttsProgressStore.updateJob(progressJobId, {
            cancelEndpoint: event.cancel_endpoint,
          });
        }
      } else if (event.type === "started") {
        ttsProgressStore.updateJob(progressJobId, {
          total: Number(event.total ?? fallbackTotal),
          completed: 0,
          detail: t("ttsStreamJob.jobStarted"),
        });
      } else if (event.type === "phase") {
        ttsProgressStore.updateJob(progressJobId, {
          total: Number(event.total ?? fallbackTotal),
          detail: resolveTtsPhaseLabel(event),
          cancelEndpoint: event.cancellable === false ? "" : undefined,
        });
      } else if (event.type === "progress") {
        const completed =
          event.completed === undefined
            ? Math.max(0, Number(event.current ?? 0))
            : Math.max(0, Number(event.completed ?? 0));
        ttsProgressStore.updateJob(progressJobId, {
          total: Number(event.total ?? fallbackTotal),
          completed,
          detail: event.ui ? translateMessage(event.ui) : options.progressDetail?.(event) ?? t("segments.synthesizingAudio"),
        });
      } else if (event.type === "complete") {
        finalPayload = event.result ?? null;
        ttsProgressStore.updateJob(progressJobId, {
          cancelEndpoint: "",
          detail: options.completeDetail ?? t("ttsStreamJob.finishing"),
        });
        options.onComplete?.(finalPayload);
      } else if (event.type === "error") {
        throw new Error(event.ui ? translateMessage(event.ui) : event.message || options.errorMessage || t("segments.ttsFailed"));
      }
    }

    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        handleStreamLine(buffer);
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";

      for (const line of lines) {
        handleStreamLine(line);
      }
    }

    if (finalPayload === null) throw new Error(t("ttsStreamJob.responseEndedWithoutAResult"));
    return {
      jobId: progressJobId,
      cancel: (completed: number) => ttsProgressStore.cancelJob(progressJobId, completed),
      backendJobId,
      result: finalPayload,
      fail: (detail?: string) => ttsProgressStore.failJob(progressJobId, detail),
      finish: (detail?: string) => ttsProgressStore.finishJob(progressJobId, detail),
    };
  } catch (error) {
    ttsProgressStore.failJob(progressJobId, options.errorMessage ?? t("ttsStreamJob.generationFailed"));
    throw error;
  }
}
