import { t } from "../i18n";
import { ref, type ComputedRef } from "vue";
import { fetchJson } from "../lib/api";

type ToastTarget = {
  pushToast(input: { type?: "success" | "error"; message: string; durationMs?: number }): string;
};

type UseViewerSpeakerLabelCommandOptions = {
  bookId: ComputedRef<string>;
  toastStore: ToastTarget;
  onApplied?: (segmentNo: number) => Promise<void> | void;
};

export function useViewerSpeakerLabelCommand(options: UseViewerSpeakerLabelCommandOptions) {
  const savingSpeakerLabel = ref(false);

  async function applySpeakerLabel(segmentNo: number, speakerKey: string) {
    const normalizedSpeakerKey = String(speakerKey || "").trim();
    if (!normalizedSpeakerKey || savingSpeakerLabel.value || !options.bookId.value) return false;

    savingSpeakerLabel.value = true;
    try {
      await fetchJson<{
        updated_items?: Array<{ segment_no?: number; speaker?: string }>;
      }>(
        `/books/${encodeURIComponent(options.bookId.value)}/speaker-labels/apply-range`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify([{ segment_no: segmentNo, speaker: normalizedSpeakerKey }]),
        },
        t("speakerLabelCommand.couldNotSaveSpeaker"),
      );
      await options.onApplied?.(segmentNo);
      options.toastStore.pushToast({
        type: "success",
        message: t("speakerLabelCommand.assigned", segmentNo, normalizedSpeakerKey),
        durationMs: 2200,
      });
      return true;
    } catch (error) {
      console.error(error);
      options.toastStore.pushToast({
        type: "error",
        message: error instanceof Error ? error.message : t("speakerLabelCommand.speakerLabelSaveFailed"),
        durationMs: 2600,
      });
      return false;
    } finally {
      savingSpeakerLabel.value = false;
    }
  }

  return {
    savingSpeakerLabel,
    applySpeakerLabel,
  };
}
