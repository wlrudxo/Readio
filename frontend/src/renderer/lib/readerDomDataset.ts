export function readReaderElementSegmentNo(element: HTMLElement) {
  const segmentNo = Number(element.dataset.readerSegmentNo ?? element.dataset.segmentNo);
  return Number.isFinite(segmentNo) ? Math.max(1, Math.round(segmentNo)) : null;
}

export function readReaderElementSegmentUid(element: HTMLElement | null | undefined) {
  return String(element?.dataset.readerSegmentUid ?? element?.dataset.segmentUid ?? "").trim() || null;
}

export function writeReaderSegmentFragmentDataset(
  element: HTMLElement,
  input: {
    segmentNo: number;
    segmentUid?: string | null;
    blockIndex?: number | string | null;
    sentenceIndex?: number | string | null;
  },
) {
  element.dataset.segmentNo = String(input.segmentNo);
  const segmentUid = String(input.segmentUid || "").trim();
  if (segmentUid) {
    element.dataset.segmentUid = segmentUid;
  } else {
    delete element.dataset.segmentUid;
  }
  if (input.blockIndex !== null && input.blockIndex !== undefined) {
    element.dataset.blockIndex = String(input.blockIndex);
  } else {
    delete element.dataset.blockIndex;
  }
  if (input.sentenceIndex !== null && input.sentenceIndex !== undefined) {
    element.dataset.sentenceIndex = String(input.sentenceIndex);
  } else {
    delete element.dataset.sentenceIndex;
  }
}

export function buildReaderSegmentSelector(segmentNo: number | string) {
  const escapedSegmentNo = CSS.escape(String(segmentNo));
  return `[data-reader-segment-no="${escapedSegmentNo}"], [data-segment-no="${escapedSegmentNo}"]`;
}
