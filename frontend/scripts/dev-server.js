process.env.NODE_ENV = "development";

import { spawn } from "node:child_process";
import { existsSync, readdirSync, statSync, watch } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import Electron from "electron";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, "..");
const tscPath = path.join(
  frontendRoot,
  "node_modules",
  "typescript",
  "lib",
  "tsc.js",
);
const electronEntry = path.join(frontendRoot, "dist-electron", "main.js");
const electronSourceDir = path.join(frontendRoot, "src", "electron");

let viteServer = null;
let electronProcess = null;
let restartQueued = false;
let rendererPort;
let shuttingDown = false;
let electronRecompileTimer = null;
let electronRecompile = Promise.resolve();

function log(scope, message) {
  console.log(`[${scope}] ${message}`);
}

function waitForFile(filePath, timeoutMs = 20000) {
  return new Promise((resolve, reject) => {
    if (existsSync(filePath)) {
      resolve();
      return;
    }

    const startedAt = Date.now();

    const timer = setInterval(() => {
      if (existsSync(filePath)) {
        clearInterval(timer);
        resolve();
        return;
      }

      if (Date.now() - startedAt > timeoutMs) {
        clearInterval(timer);
        reject(new Error(`Timed out waiting for ${filePath}`));
      }
    }, 200);
  });
}

function compileElectronMain({ watchMode = false } = {}) {
  return new Promise((resolve, reject) => {
    const args = [tscPath, "-p", "tsconfig.electron.json"];
    if (watchMode) {
      args.push("--watch", "--preserveWatchOutput");
    }

    const child = spawn(process.execPath, args, {
      cwd: frontendRoot,
      stdio: ["ignore", "pipe", "pipe"],
    });

    let resolved = false;

    child.stdout.on("data", (chunk) => {
      const text = chunk.toString();
      process.stdout.write(`[tsc] ${text}`);

      if (
        watchMode &&
        !resolved &&
        (text.includes("Found 0 errors") || text.includes("Watching for file changes"))
      ) {
        resolved = true;
        resolve(child);
      }
    });

    child.stderr.on("data", (chunk) => {
      process.stderr.write(`[tsc] ${chunk.toString()}`);
    });

    child.on("exit", (code) => {
      if (!watchMode && code === 0 && !resolved) {
        resolved = true;
        resolve(child);
        return;
      }

      if (!resolved) {
        reject(new Error(`tsc exited with code ${code}`));
      }
    });
  });
}

function startElectron() {
  if (!existsSync(electronEntry)) {
    log("electron", `compiled entry missing: ${electronEntry}`);
    return;
  }

  if (electronProcess) {
    return;
  }

  log("electron", "starting Electron process");
  electronProcess = spawn(Electron, [".", String(rendererPort)], {
    cwd: frontendRoot,
    stdio: ["ignore", "pipe", "pipe"],
  });

  electronProcess.stdout.on("data", (chunk) => {
    process.stdout.write(`[electron] ${chunk.toString()}`);
  });

  electronProcess.stderr.on("data", (chunk) => {
    process.stderr.write(`[electron] ${chunk.toString()}`);
  });

  electronProcess.on("exit", (code) => {
    log("electron", `process exited with code ${code ?? "null"}`);
    electronProcess = null;
    if (restartQueued) {
      restartQueued = false;
      startElectron();
      return;
    }
    void shutdown(code ?? 0);
  });
}

function restartElectron() {
  if (!electronProcess) {
    startElectron();
    return;
  }

  restartQueued = true;
  electronProcess.kill();
}

async function shutdown(exitCode = 0) {
  if (shuttingDown) {
    return;
  }
  shuttingDown = true;
  clearTimeout(electronRecompileTimer);

  if (electronProcess) {
    electronProcess.kill();
    electronProcess = null;
  }

  if (viteServer) {
    await viteServer.close();
    viteServer = null;
  }

  process.exit(exitCode);
}

async function start() {
  console.log("============================================");
  console.log("== Starting Electron + Vite Dev Server... ==");
  console.log("============================================");

  const electronCompile = compileElectronMain();
  viteServer = await createServer({
    configFile: path.join(frontendRoot, "vite.config.ts"),
    mode: "development",
  });

  const [server] = await Promise.all([viteServer.listen(), electronCompile]);
  rendererPort = server.config.server.port;
  log("vite", `renderer ready at http://127.0.0.1:${rendererPort}`);
  await waitForFile(electronEntry);
  startElectron();

  // On Windows fs.watch also fires when a file is only read (its access time changes), e.g. by a
  // typecheck or grep. Restart only when a source's (mtime, size) actually changed.
  const sourceSignature = (name) => {
    try {
      const stat = statSync(path.join(electronSourceDir, name));
      return `${stat.mtimeMs}:${stat.size}`;
    } catch {
      return "missing";
    }
  };
  const sourceSignatures = new Map(
    readdirSync(electronSourceDir, { recursive: true })
      .filter((name) => /\.c?ts$/.test(name))
      .map((name) => [name, sourceSignature(name)]),
  );

  watch(electronSourceDir, { recursive: true }, (_eventType, filename) => {
    if (!filename || !/\.c?ts$/.test(filename)) {
      return;
    }
    const signature = sourceSignature(filename);
    if (sourceSignatures.get(filename) === signature) {
      return;
    }
    sourceSignatures.set(filename, signature);

    clearTimeout(electronRecompileTimer);
    electronRecompileTimer = setTimeout(() => {
      electronRecompile = electronRecompile
        .then(async () => {
          log("watch", `main process change detected: ${filename}`);
          await compileElectronMain();
          restartElectron();
        })
        .catch((error) => {
          console.error("[watch] failed to recompile main process:", error);
        });
    }, 100);
  });
}

start().catch((error) => {
  console.error("[dev-server] failed to start:", error);
  process.exit(1);
});

process.on("SIGINT", () => {
  void shutdown(0);
});

process.on("SIGTERM", () => {
  void shutdown(0);
});
