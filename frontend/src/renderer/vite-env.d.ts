/// <reference types="vite/client" />

type ElectronIpc = {
  invoke: (channel: string, ...args: unknown[]) => Promise<unknown>;
  send: (channel: string, ...args: unknown[]) => void;
  on: (channel: string, listener: (...args: unknown[]) => void) => () => void;
};

declare global {
  interface Window {
    electronIpc?: ElectronIpc;
  }
}

export {};
