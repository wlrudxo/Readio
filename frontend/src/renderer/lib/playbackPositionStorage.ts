import { getListeningRecord, loadListeningState, saveListeningRecord } from "./listeningState";

/** Shared with packages, other PCs, and Readio: a sentence UID and the time inside that sentence. */
export type StoredPlaybackPosition = {
  segment_uid: string;
  offset_ms: number;
};

export async function getStoredPlaybackPosition(bookId: string) {
  await loadListeningState(bookId);
  return getListeningRecord<StoredPlaybackPosition>(bookId, "playback/position");
}

export function writeStoredPlaybackPosition(bookId: string, position: StoredPlaybackPosition) {
  return saveListeningRecord(bookId, "playback/position", position);
}
