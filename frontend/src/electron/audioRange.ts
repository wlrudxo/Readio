export type AudioRange = { status: 200 | 206 | 416; start: number; end: number };

/** Resolve one byte range; unsupported/malformed ranges fall back to the whole file. */
export function resolveAudioRange(header: string | null, size: number): AudioRange {
  const whole: AudioRange = { status: 200, start: 0, end: size - 1 };
  const range = /^bytes=(\d*)-(\d*)$/.exec(header ?? "");
  if (!range || (!range[1] && !range[2])) return whole;
  const invalid: AudioRange = { status: 416, start: 0, end: -1 };
  if (size === 0) return invalid;
  if (!range[1]) {
    const suffix = Number(range[2]);
    if (suffix <= 0) return invalid;
    return { status: 206, start: Math.max(0, size - suffix), end: size - 1 };
  }
  const start = Number(range[1]);
  const requestedEnd = range[2] ? Math.min(Number(range[2]), size - 1) : size - 1;
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(requestedEnd)
      || start >= size || requestedEnd < start) return invalid;
  return { status: 206, start, end: Math.min(requestedEnd, size - 1) };
}
