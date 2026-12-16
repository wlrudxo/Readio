import { app, BrowserWindow, dialog, ipcMain, type OpenDialogOptions } from "electron";
import fs from "node:fs";
import path from "node:path";

const audioPickerExtensions = ["wav", "mp3", "ogg", "ogx"];

type DialogState = {
  audioFolderParentPath?: string;
};

function getDialogStatePath() {
  return path.join(app.getPath("userData"), "dialog-state.json");
}

function readAudioFolderParentPath() {
  try {
    const state = JSON.parse(fs.readFileSync(getDialogStatePath(), "utf8")) as DialogState;
    const candidate = String(state.audioFolderParentPath || "").trim();
    if (candidate && fs.statSync(candidate).isDirectory()) {
      return candidate;
    }
  } catch {
    // Dialog positioning is presentation-only; fall back to the native default.
  }
  return undefined;
}

function saveAudioFolderParentPath(folderPath: string) {
  try {
    const statePath = getDialogStatePath();
    fs.mkdirSync(path.dirname(statePath), { recursive: true });
    fs.writeFileSync(
      statePath,
      `${JSON.stringify({ audioFolderParentPath: path.dirname(folderPath) }, null, 2)}\n`,
      "utf8",
    );
  } catch {
    // Keep folder selection usable even when optional dialog state cannot be saved.
  }
}

function showOpenDialog(options: OpenDialogOptions) {
  const win = BrowserWindow.getFocusedWindow();
  return win ? dialog.showOpenDialog(win, options) : dialog.showOpenDialog(options);
}

export function registerFileDialogs(audioFileExtensions: ReadonlySet<string>) {
  ipcMain.handle("dialog:pick-package", async (_event, name: string) => {
    const options: OpenDialogOptions = {
      properties: ["openFile"], filters: [{ name, extensions: ["abk"] }],
    };
    const result = await showOpenDialog(options);
    return result.canceled ? null : result.filePaths[0];
  });

  ipcMain.handle("dialog:pick-epub", async () => {
    const options: OpenDialogOptions = {
      properties: ["openFile"],
      filters: [{ name: "EPUB", extensions: ["epub"] }],
    };
    const result = await showOpenDialog(options);
    if (result.canceled || result.filePaths.length === 0) {
      return null;
    }
    return result.filePaths[0];
  });

  ipcMain.handle("dialog:pick-audio", async (_event, name: string) => {
    const options: OpenDialogOptions = {
      properties: ["openFile"],
      filters: [{ name, extensions: audioPickerExtensions }],
    };
    const result = await showOpenDialog(options);
    if (result.canceled || result.filePaths.length === 0) {
      return null;
    }
    return result.filePaths[0];
  });

  ipcMain.handle("dialog:pick-audio-files", async (_event, name: string) => {
    const options: OpenDialogOptions = {
      properties: ["openFile", "multiSelections"],
      filters: [{ name, extensions: audioPickerExtensions }],
    };
    const result = await showOpenDialog(options);
    if (result.canceled || result.filePaths.length === 0) {
      return null;
    }
    return result.filePaths;
  });

  ipcMain.handle("dialog:pick-audio-folder-files", async () => {
    const options: OpenDialogOptions = {
      properties: ["openDirectory"],
      defaultPath: readAudioFolderParentPath(),
    };
    const result = await showOpenDialog(options);
    if (result.canceled || result.filePaths.length === 0) return null;

    const folderPath = result.filePaths[0];
    saveAudioFolderParentPath(folderPath);
    return fs.readdirSync(folderPath, { withFileTypes: true })
      .filter((entry) => entry.isFile() && audioFileExtensions.has(path.extname(entry.name).toLowerCase()))
      .map((entry) => path.join(folderPath, entry.name))
      .sort((left, right) => left.localeCompare(right));
  });

  ipcMain.handle("dialog:pick-folder", async () => {
    const options: OpenDialogOptions = {
      properties: ["openDirectory", "createDirectory"],
    };
    const result = await showOpenDialog(options);
    if (result.canceled || result.filePaths.length === 0) {
      return null;
    }
    return result.filePaths[0];
  });
}
