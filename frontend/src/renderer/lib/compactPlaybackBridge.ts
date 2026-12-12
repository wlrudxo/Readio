import type { CompactPlaybackCommandPayload, CompactPlaybackSnapshot } from "../types/playback";
import { onElectron, sendElectron } from "./electronBridge";

let initialized = false;

export function publishCompactPlaybackSnapshot(snapshot: CompactPlaybackSnapshot) {
  sendElectron("playback:state", snapshot);
}

export function initializeCompactPlaybackBridge(options: {
  getSnapshot: () => CompactPlaybackSnapshot;
  onCommand: (payload: CompactPlaybackCommandPayload) => void;
}) {
  if (initialized) return;
  initialized = true;
  onElectron("playback:command", (payload: CompactPlaybackCommandPayload) => {
    options.onCommand(payload);
  });
  onElectron("playback:request-state", () => {
    publishCompactPlaybackSnapshot(options.getSnapshot());
  });
}
