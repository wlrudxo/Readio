import type {
  ReaderDocumentSegmentRange,
  ReaderDocumentPayload,
  ReaderSegmentRange,
  ReaderSegmentNoIndexItem,
  ReaderSegmentUidIndexItem,
  ReaderSpineBoundary,
} from "../types/viewer";

type ReaderPathLike = {
  path?: string | null;
};

export type ReaderSegmentLocation = {
  segmentNo: number;
  segmentUid: string | null;
  path: string;
  blockIndex: number | null;
};

export type ReaderSegmentLocationIndex = {
  byNo: Map<number, ReaderSegmentLocation>;
  byUid: Map<string, ReaderSegmentLocation>;
};

export function normalizeViewerSegmentNo(value: number | string | null | undefined) {
  if (value === null || value === undefined || value === "") return null;
  const segmentNo = Number(value);
  return Number.isFinite(segmentNo) && segmentNo >= 1 ? Math.max(1, Math.round(segmentNo)) : null;
}

export function getOrderedReaderPaths(items: ReaderPathLike[]) {
  return items
    .map((item) => String(item.path || "").trim())
    .filter((path, index, paths) => Boolean(path) && paths.indexOf(path) === index);
}

export function readerBoundaryHasSegments(boundary: ReaderSpineBoundary | null | undefined) {
  return Boolean(
    boundary?.hasSegments ||
      boundary?.hasAnchors ||
      boundary?.hasTextSegments ||
      boundary?.hasTextAnchors,
  );
}

export function resolveReaderRangeStart(
  range: ReaderSegmentRange | ReaderDocumentSegmentRange | null | undefined,
) {
  return (
    normalizeViewerSegmentNo(range?.start_segment_no) ??
    normalizeViewerSegmentNo(range?.start_text_segment_no)
  );
}

export function resolveReaderRangeEnd(
  range: ReaderSegmentRange | ReaderDocumentSegmentRange | null | undefined,
) {
  return (
    normalizeViewerSegmentNo(range?.end_segment_no) ??
    normalizeViewerSegmentNo(range?.end_text_segment_no)
  );
}

export function resolveReaderBoundaryFirstSegmentNo(boundary: ReaderSpineBoundary | null | undefined) {
  return (
    normalizeViewerSegmentNo(boundary?.firstSegmentNo) ??
    normalizeViewerSegmentNo(boundary?.firstTextSegmentNo)
  );
}

export function resolveReaderBoundaryLastSegmentNo(boundary: ReaderSpineBoundary | null | undefined) {
  return (
    normalizeViewerSegmentNo(boundary?.lastSegmentNo) ??
    normalizeViewerSegmentNo(boundary?.lastTextSegmentNo)
  );
}

export function resolveReaderSegmentLocation(
  segmentNo: number | null,
  segmentNoIndex?: Record<string, ReaderSegmentNoIndexItem>,
): ReaderSegmentLocation | null {
  const normalizedSegmentNo = normalizeViewerSegmentNo(segmentNo);
  if (normalizedSegmentNo === null) {
    return null;
  }
  const indexEntry = segmentNoIndex?.[String(normalizedSegmentNo)];
  const path = String(indexEntry?.path || "").trim();
  if (!path) {
    return null;
  }
  const blockIndex = normalizeViewerSegmentNo(indexEntry?.blockIndex);
  return {
    segmentNo: normalizedSegmentNo,
    segmentUid: String(indexEntry?.segmentUid || "").trim() || null,
    path,
    blockIndex,
  };
}

function locationFromUidEntry(
  segmentUid: string,
  entry: ReaderSegmentUidIndexItem | null | undefined,
): ReaderSegmentLocation | null {
  const normalizedSegmentUid = String(segmentUid || "").trim();
  const segmentNo = normalizeViewerSegmentNo(entry?.segmentNo);
  const path = String(entry?.path || "").trim();
  if (!normalizedSegmentUid || segmentNo === null || !path) {
    return null;
  }
  return {
    segmentNo,
    segmentUid: normalizedSegmentUid,
    path,
    blockIndex: normalizeViewerSegmentNo(entry?.blockIndex),
  };
}

export function createReaderSegmentLocationIndex(
  payload: Pick<ReaderDocumentPayload, "segment_no_index" | "segment_uid_index"> | null | undefined,
): ReaderSegmentLocationIndex {
  const byNo = new Map<number, ReaderSegmentLocation>();
  const byUid = new Map<string, ReaderSegmentLocation>();

  for (const [segmentUid, entry] of Object.entries(payload?.segment_uid_index ?? {})) {
    const location = locationFromUidEntry(segmentUid, entry);
    if (!location) continue;
    byUid.set(location.segmentUid as string, location);
  }

  for (const entry of Object.values(payload?.segment_no_index ?? {})) {
    const location = resolveReaderSegmentLocation(normalizeViewerSegmentNo(entry.segmentNo), payload?.segment_no_index);
    const segmentUid = String(entry.segmentUid || "").trim();
    if (!location || !segmentUid) continue;
    const locationWithUid = {
      ...location,
      segmentUid,
    };
    byNo.set(locationWithUid.segmentNo, locationWithUid);
    if (!byUid.has(segmentUid)) {
      byUid.set(segmentUid, locationWithUid);
    }
  }

  return { byNo, byUid };
}

export function resolveReaderSegmentLocationByUid(
  segmentUid: string | null | undefined,
  locationIndex: ReaderSegmentLocationIndex,
) {
  const normalizedSegmentUid = String(segmentUid || "").trim();
  if (!normalizedSegmentUid) return null;
  return locationIndex.byUid.get(normalizedSegmentUid) ?? null;
}

export function resolveReaderSegmentNosForUids(
  segmentUids: Iterable<string | null | undefined>,
  locationIndex: ReaderSegmentLocationIndex,
) {
  const segmentNos = new Set<number>();
  for (const segmentUid of segmentUids) {
    const location = resolveReaderSegmentLocationByUid(segmentUid, locationIndex);
    if (location) {
      segmentNos.add(location.segmentNo);
    }
  }
  return segmentNos;
}

export function resolveReaderPathForSegmentNo(
  segmentNo: number | null,
  segmentNoIndex?: Record<string, ReaderSegmentNoIndexItem>,
) {
  return resolveReaderSegmentLocation(segmentNo, segmentNoIndex)?.path ?? "";
}
