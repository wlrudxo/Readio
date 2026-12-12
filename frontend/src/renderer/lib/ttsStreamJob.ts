import { useTtsProgressStore } from "../store/ttsProgressStore";
import { apiUrl, extractApiError } from "./api";

export type TtsStreamEvent<T> =
  | { type: "job"; job_id?: string; cancel_endpoint?: string }
  | { type: "started"; total?: number }
  | { type: "phase"; phase?: string; cancellable?: boolean; message?: string; duration_sec?: number; total?: number }
  | { type: "progress"; current?: number; completed?: number; total?: number; segment_no?: number; message?: string }
  | { type: "complete"; result?: T }
  | { type: "error"; message?: string };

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
  if (event.message) return event.message;
  if (event.phase === "model_loading") return "모델 불러오는 중";
  if (event.phase === "model_loaded") return "모델 준비 완료";
  if (event.phase === "reference_encoding") return "참조 음성 인코딩 중";
  if (event.phase === "synthesizing") return "음성 합성 중";
  if (event.phase === "checkpoint_publishing") return "중간 저장 중";
  if (event.phase === "checkpoint_published") return "중간 저장 완료";
  if (event.phase === "cancel_checkpoint") return "중지 처리 중";
  return "생성 준비 중";
}

export async function runTtsStreamJob<T>(options: RunTtsStreamJobOptions<T>): Promise<RunTtsStreamJobResult<T>> {
  const ttsProgressStore = useTtsProgressStore();
  const fallbackTotal = Math.max(1, Math.round(Number(options.total ?? 1)));
  const progressJobId = ttsProgressStore.startJob({
    title: options.title,
    detail: options.initialDetail ?? "생성 준비 중",
    total: fallbackTotal,
  });

  let finalPayload: T | null = null;
  let backendJobId = "";

  try {
    const response = await fetch(apiUrl(options.endpoint), options.request);
    if (!response.ok) {
      throw new Error(await extractApiError(response, `${options.errorPrefix ?? "TTS generation failed"}: ${response.status}`));
    }
    if (!response.body) {
      throw new Error(options.emptyBodyMessage ?? "Streaming response body is missing");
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
          detail: "작업 시작",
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
          detail: options.progressDetail?.(event) ?? "음성 합성 중",
        });
      } else if (event.type === "complete") {
        finalPayload = event.result ?? null;
        ttsProgressStore.updateJob(progressJobId, {
          cancelEndpoint: "",
          detail: options.completeDetail ?? "마무리 중",
        });
        options.onComplete?.(finalPayload);
      } else if (event.type === "error") {
        throw new Error(event.message || options.errorMessage || "TTS generation failed");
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

    if (finalPayload === null) throw new Error("완료 결과 없이 응답이 종료됐습니다.");
    return {
      jobId: progressJobId,
      cancel: (completed: number) => ttsProgressStore.cancelJob(progressJobId, completed),
      backendJobId,
      result: finalPayload,
      fail: (detail?: string) => ttsProgressStore.failJob(progressJobId, detail),
      finish: (detail?: string) => ttsProgressStore.finishJob(progressJobId, detail),
    };
  } catch (error) {
    ttsProgressStore.failJob(progressJobId, options.errorMessage ?? "생성 실패");
    throw error;
  }
}
