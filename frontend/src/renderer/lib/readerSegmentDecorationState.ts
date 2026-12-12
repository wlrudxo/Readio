import type { TtsSegmentViewItem } from "../components/viewer/ViewerWorkspaceProduction.types";
import { normalizeViewerSegmentNo } from "./readerLocation";

export const SEGMENT_LABELED_CLASS = "reader-segment-labeled";
export const SEGMENT_AUDIO_CLASS = "reader-segment-audio";
export const SEGMENT_STALE_CLASS = "reader-segment-stale";
export const SEGMENT_NEEDS_REGEN_CLASS = "reader-segment-needs-regen";
export const SEGMENT_MISSING_AUDIO_CLASS = "reader-segment-missing-audio";

export const SEGMENT_STATUS_CLASSES = [
  SEGMENT_LABELED_CLASS,
  SEGMENT_AUDIO_CLASS,
  SEGMENT_STALE_CLASS,
  SEGMENT_NEEDS_REGEN_CLASS,
  SEGMENT_MISSING_AUDIO_CLASS,
] as const;

function getSegmentNo(segment: Pick<TtsSegmentViewItem, "segment_no">) {
  return normalizeViewerSegmentNo(segment.segment_no);
}

export function buildPathDecorationSignature(
  path: string,
  segments: TtsSegmentViewItem[],
  ttsStatusEnabled: boolean,
  segmentStatusEnabled: boolean,
) {
  const normalizedSegments = [...segments].sort(
    (left, right) => (getSegmentNo(left) ?? 0) - (getSegmentNo(right) ?? 0),
  );
  return JSON.stringify({
    path,
    ttsStatusEnabled,
    segmentStatusEnabled,
    segments: normalizedSegments.map((segment) => ({
      segment_no: getSegmentNo(segment),
      segment_uid: segment.segment_uid ?? null,
      block_index: Number(segment.block_index),
      sentence_index: Number(segment.sentence_index),
      text_start: Number(segment.text_start),
      text_end: Number(segment.text_end),
      stale: Boolean(segment.stale),
      needs_regen: Boolean(segment.needs_regen),
      has_segment_audio: Boolean(segment.has_segment_audio),
      status_category: segment.status_category ?? null,
      speaker: segment.speaker ?? null,
    })),
  });
}

export function resolveSegmentStatusClass(segment: TtsSegmentViewItem) {
  const category = String(segment.status_category || "");
  if (category === "needs_regen") return SEGMENT_NEEDS_REGEN_CLASS;
  if (category === "missing_audio") return SEGMENT_MISSING_AUDIO_CLASS;
  if (category === "generated") return SEGMENT_AUDIO_CLASS;
  if (category === "labeled") return SEGMENT_LABELED_CLASS;
  if (category === "skipped") return SEGMENT_LABELED_CLASS;
  if (category === "unlabeled") return "";

  if (segment.stale || segment.needs_regen) return SEGMENT_STALE_CLASS;
  if (segment.has_segment_audio) return SEGMENT_AUDIO_CLASS;
  if (segment.speaker) return SEGMENT_LABELED_CLASS;
  return "";
}
