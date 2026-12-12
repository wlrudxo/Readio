import { app, BrowserWindow, ipcMain, protocol, shell, type WebPreferences } from "electron";
import { spawn } from "node:child_process";
import fs from "node:fs";
import { Readable } from "node:stream";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { registerFileDialogs } from "./fileDialogs.js";
import { resolveAudioRange } from "./audioRange.js";

function configureLocalUserDataPath() {
  if (process.platform !== "win32") return;
  const localAppData = String(process.env.LOCALAPPDATA || "").trim();
  if (!localAppData) {
    throw new Error("LOCALAPPDATA is required for Electron runtime data on Windows");
  }

  const previousUserDataPath = app.getPath("userData");
  const localUserDataPath = path.join(localAppData, "AI_AudioBookMaker", "electron");
  if (!fs.existsSync(localUserDataPath) && fs.existsSync(previousUserDataPath)) {
    fs.mkdirSync(path.dirname(localUserDataPath), { recursive: true });
    fs.renameSync(previousUserDataPath, localUserDataPath);
  }
  app.setPath("userData", localUserDataPath);
}

configureLocalUserDataPath();

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const isDev = !app.isPackaged;
const rendererPort = process.argv[2] || "4173";
const appIconFileName = process.platform === "win32" ? "app-icon.ico" : "app-icon.png";
const appIconPath = app.isPackaged
  ? path.join(process.resourcesPath, "icons", appIconFileName)
  : path.resolve(__dirname, "../icons", appIconFileName);
const repoRoot = app.isPackaged
  ? path.resolve(process.resourcesPath, "..")
  : path.resolve(__dirname, "..", "..");
const backendPort = "8710";
const backendPythonPath = path.join(repoRoot, "backend", ".venv", "Scripts", "python.exe");
const backendLogPath = path.join(repoRoot, "backend", "logs", "electron-backend.log");
const backendHealthUrl = `http://127.0.0.1:${backendPort}/health`;
const audioMimeTypes: Record<string, string> = {
  ".wav": "audio/wav",
  ".mp3": "audio/mpeg",
  ".opus": "audio/ogg",
  ".ogg": "audio/ogg",
  ".ogx": "audio/ogg",
};
const audioFileExtensions = new Set(Object.keys(audioMimeTypes));
const viewerTocSidebarWidth = 21 * 16;
const viewerMinimumReadingWidth = 680;
const mainWindowMinWidth = viewerTocSidebarWidth + viewerMinimumReadingWidth;

// Renderers run sandboxed; Node access goes through the preload IPC bridge only.
const rendererWebPreferences: WebPreferences = {
  preload: path.join(__dirname, "preload.cjs"),
  contextIsolation: true,
  nodeIntegration: false,
  sandbox: true,
};

protocol.registerSchemesAsPrivileged([
  { scheme: "local-audio", privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true } },
]);

let mainWindow: BrowserWindow | null = null;
let compactWindow: BrowserWindow | null = null;
let backendProcess: ReturnType<typeof spawn> | null = null;
let latestPlaybackState: unknown = null;

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function isBackendHealthy() {
  try {
    const response = await fetch(backendHealthUrl, { signal: AbortSignal.timeout(1000) });
    return response.ok;
  } catch {
    return false;
  }
}

async function waitForBackend(timeoutMs = 20000) {
  const startedAt = Date.now();
  while (Date.now() - startedAt < timeoutMs) {
    if (await isBackendHealthy()) {
      return true;
    }
    await sleep(100);
  }
  return false;
}

function appendBackendLog(message: string) {
  try {
    fs.mkdirSync(path.dirname(backendLogPath), { recursive: true });
    fs.appendFileSync(backendLogPath, message);
  } catch {
    // The backend still starts without file logging if the log path is unavailable.
  }
}

async function ensureBackendRunning() {
  if (await isBackendHealthy()) {
    return;
  }

  if (!fs.existsSync(backendPythonPath)) {
    appendBackendLog(`[electron] backend python missing: ${backendPythonPath}\n`);
    return;
  }

  appendBackendLog(`\n[electron] starting backend at ${new Date().toISOString()}\n`);
  const child = spawn(
    backendPythonPath,
    ["-m", "uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", backendPort],
    {
      cwd: repoRoot,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  backendProcess = child;

  child.stdout.on("data", (chunk) => appendBackendLog(chunk.toString()));
  child.stderr.on("data", (chunk) => appendBackendLog(chunk.toString()));
  child.on("error", (error) => {
    appendBackendLog(`[electron] backend process error: ${error.message}\n`);
    if (!child.pid && backendProcess === child) {
      backendProcess = null;
    }
  });
  child.on("exit", (code, signal) => {
    appendBackendLog(`[electron] backend exited code=${code ?? "null"} signal=${signal ?? "null"}\n`);
    backendProcess = null;
  });

  const healthy = await waitForBackend();
  if (!healthy) {
    appendBackendLog("[electron] backend health check timed out\n");
  }
}

function stopBackend() {
  if (!backendProcess || backendProcess.killed) {
    return;
  }
  backendProcess.kill();
  backendProcess = null;
}

function isCompactWindowOpen() {
  return Boolean(compactWindow && !compactWindow.isDestroyed());
}

function publishCompactWindowState() {
  mainWindow?.webContents.send("compact-window:state", {
    open: isCompactWindowOpen(),
  });
}

function publishPlaybackStateToCompactWindow() {
  if (!compactWindow || compactWindow.isDestroyed() || latestPlaybackState === null) {
    return;
  }
  compactWindow.webContents.send("playback:state", latestPlaybackState);
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1440,
    height: 960,
    minWidth: mainWindowMinWidth,
    minHeight: 760,
    title: "Readio Studio",
    icon: appIconPath,
    backgroundColor: "#f5efe4",
    frame: false,
    titleBarStyle: "hidden",
    fullscreenable: true,
    autoHideMenuBar: true,
    webPreferences: rendererWebPreferences,
  });
  mainWindow = win;
  win.on("closed", () => {
    if (mainWindow === win) {
      mainWindow = null;
    }
  });
  win.setMenuBarVisibility(false);

  if (isDev) {
    void win.loadURL(`http://127.0.0.1:${rendererPort}`);
    if (process.env.AUDIOBOOKMAKER_OPEN_DEVTOOLS === "1") {
      win.webContents.openDevTools({ mode: "detach" });
    }
    return;
  }

  void win.loadFile(path.resolve(__dirname, "../dist/index.html"));
}

function loadRendererRoute(win: BrowserWindow, route = "") {
  if (isDev) {
    void win.loadURL(`http://127.0.0.1:${rendererPort}/#${route}`);
    return;
  }
  void win.loadFile(path.resolve(__dirname, "../dist/index.html"), { hash: route.replace(/^#?\/?/, "") });
}

function createCompactWindow() {
  if (compactWindow && !compactWindow.isDestroyed()) {
    compactWindow.show();
    compactWindow.focus();
    publishCompactWindowState();
    publishPlaybackStateToCompactWindow();
    return;
  }

  compactWindow = new BrowserWindow({
    width: 520,
    height: 470,
    minWidth: 460,
    minHeight: 440,
    title: "Compact Player",
    icon: appIconPath,
    backgroundColor: "#ffffff",
    frame: false,
    titleBarStyle: "hidden",
    fullscreenable: false,
    alwaysOnTop: true,
    autoHideMenuBar: true,
    webPreferences: rendererWebPreferences,
  });
  compactWindow.setMenuBarVisibility(false);
  compactWindow.on("closed", () => {
    compactWindow = null;
    publishCompactWindowState();
  });
  compactWindow.webContents.once("did-finish-load", () => {
    publishPlaybackStateToCompactWindow();
    if (latestPlaybackState === null) {
      mainWindow?.webContents.send("playback:request-state");
    }
  });
  loadRendererRoute(compactWindow, "/compact-player");
  publishCompactWindowState();
}

// EPUB content is rendered in the app window, so never let it open windows or navigate away.
app.on("web-contents-created", (_event, contents) => {
  contents.setWindowOpenHandler(() => ({ action: "deny" }));
  contents.on("will-navigate", (event, url) => {
    if (url.split("#")[0] !== contents.getURL().split("#")[0]) {
      event.preventDefault();
    }
  });
});

app.whenReady().then(() => {
  // Serves local audio files (TTS samples, system sounds) to the renderer: local-audio://file/?path=<absolute path>
  protocol.handle("local-audio", (request) => {
    const filePath = new URL(request.url).searchParams.get("path") ?? "";
    const mimeType = audioMimeTypes[path.extname(filePath).toLowerCase()];
    if (!path.isAbsolute(filePath) || !mimeType) {
      return new Response(`Not a local audio file: ${filePath}`, { status: 403 });
    }
    const size = fs.statSync(filePath, { throwIfNoEntry: false })?.size;
    if (size === undefined) {
      return new Response(`Audio file not found: ${filePath}`, { status: 404 });
    }
    // Media elements need byte ranges to know the duration and to seek.
    const { status, start, end } = resolveAudioRange(request.headers.get("range"), size);
    if (status === 416) {
      return new Response(null, { status, headers: { "Content-Range": `bytes */${size}` } });
    }
    const body = size === 0 ? null : Readable.toWeb(fs.createReadStream(filePath, { start, end })) as ReadableStream;
    return new Response(body, {
      status,
      headers: {
        "Content-Type": mimeType,
        "Content-Length": String(end - start + 1),
        "Accept-Ranges": "bytes",
        ...(status === 206 ? { "Content-Range": `bytes ${start}-${end}/${size}` } : {}),
      },
    });
  });

  ipcMain.handle("window:minimize", () => {
    BrowserWindow.getFocusedWindow()?.minimize();
  });

  ipcMain.handle("window:maximize-toggle", () => {
    const win = BrowserWindow.getFocusedWindow();
    if (!win) {
      return false;
    }
    if (win.isMaximized()) {
      win.unmaximize();
      return false;
    }
    win.maximize();
    return true;
  });

  ipcMain.handle("window:close", () => {
    BrowserWindow.getFocusedWindow()?.close();
  });

  ipcMain.handle("compact-window:open", () => {
    createCompactWindow();
  });

  ipcMain.handle("compact-window:is-open", () => {
    return isCompactWindowOpen();
  });

  ipcMain.handle("compact-window:toggle-always-on-top", () => {
    if (!compactWindow || compactWindow.isDestroyed()) {
      return false;
    }
    const next = !compactWindow.isAlwaysOnTop();
    compactWindow.setAlwaysOnTop(next);
    return next;
  });

  ipcMain.handle("compact-window:is-always-on-top", () => {
    return Boolean(compactWindow && !compactWindow.isDestroyed() && compactWindow.isAlwaysOnTop());
  });

  ipcMain.on("playback:state", (_event, payload) => {
    latestPlaybackState = payload;
    publishPlaybackStateToCompactWindow();
  });

  ipcMain.on("compact-window:command", (_event, payload) => {
    mainWindow?.webContents.send("playback:command", payload);
  });

  ipcMain.on("compact-window:request-state", () => {
    publishPlaybackStateToCompactWindow();
    if (latestPlaybackState === null) {
      mainWindow?.webContents.send("playback:request-state");
    }
  });

  registerFileDialogs(audioFileExtensions);

  ipcMain.handle("shell:open-path", async (_event, targetPath: string) => {
    const normalizedPath = String(targetPath || "").trim();
    if (!normalizedPath) {
      return { ok: false, error: "Path is empty" };
    }
    // Only folders: opening an arbitrary file path would launch it.
    if (!fs.statSync(normalizedPath, { throwIfNoEntry: false })?.isDirectory()) {
      return { ok: false, error: `Not a folder: ${normalizedPath}` };
    }
    const error = await shell.openPath(normalizedPath);
    return { ok: !error, error: error || null };
  });

  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });

  // Start the backend after the window is visible so startup latency is not
  // blocked by the backend health check. Renderer-side API calls retry until
  // the backend becomes reachable.
  void ensureBackendRunning();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("before-quit", () => {
  stopBackend();
});
