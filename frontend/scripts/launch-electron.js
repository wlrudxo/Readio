import { spawn } from "node:child_process";
import Electron from "electron";

const child = spawn(Electron, ["."], {
  stdio: "inherit",
});

child.on("exit", (code) => {
  process.exit(code ?? 0);
});
