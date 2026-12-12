import { invokeElectron, onElectron } from "./electronBridge";

export type CompactWindowStatePayload = {
  open?: boolean;
};

export async function openCompactWindow() {
  await invokeElectron("compact-window:open");
}

export async function isCompactWindowOpen() {
  return Boolean(await invokeElectron<boolean>("compact-window:is-open"));
}

/** Returns an unsubscribe function. */
export function onCompactWindowState(listener: (payload: CompactWindowStatePayload) => void) {
  return onElectron("compact-window:state", listener);
}
