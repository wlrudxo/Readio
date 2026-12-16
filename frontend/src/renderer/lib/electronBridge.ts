import { t } from "../i18n";

const ipc = window.electronIpc ?? null;

export const hasElectron = Boolean(ipc);

export async function invokeElectron<T = unknown>(channel: string, ...args: unknown[]) {
  if (!ipc) {
    throw new Error(t("app.ipc"));
  }
  if (channel === "dialog:pick-package") args.push(t("app.audiobookPackage"));
  if (channel === "dialog:pick-audio" || channel === "dialog:pick-audio-files") args.push(t("app.audio"));
  return (await ipc.invoke(channel, ...args)) as T;
}

export function sendElectron(channel: string, ...args: unknown[]) {
  ipc?.send(channel, ...args);
}

/** Returns an unsubscribe function. */
export function onElectron<TArgs extends unknown[]>(channel: string, listener: (...args: TArgs) => void) {
  return ipc?.on(channel, listener as (...args: unknown[]) => void) ?? (() => {});
}

/** Local audio files (TTS samples, system sounds) are served by the Electron `local-audio` protocol. */
export function localAudioUrl(filePath: string, revision?: number) {
  const url = `local-audio://file/?path=${encodeURIComponent(filePath)}`;
  return revision === undefined ? url : `${url}&v=${revision}`;
}
