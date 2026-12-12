import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../src/electron/fileDialogs.ts", import.meta.url), "utf8");
const code = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
}).outputText;

function fixture(win, result) {
  const handlers = new Map();
  const calls = [];
  const folder = path.resolve("fixtures/audio");
  const saved = [];
  const electron = {
    BrowserWindow: { getFocusedWindow: () => win },
    ipcMain: { handle: (channel, fn) => handlers.set(channel, fn) },
    dialog: { showOpenDialog: async (...args) => { calls.push(args); return result; } },
    app: { getPath: () => path.resolve("fixtures/user") },
  };
  const fs = {
    readFileSync: () => JSON.stringify({ audioFolderParentPath: path.dirname(folder) }),
    statSync: () => ({ isDirectory: () => true }),
    mkdirSync() {},
    writeFileSync: (_, json) => saved.push(JSON.parse(json)),
    readdirSync: () => ["subdir.mp3", "b.OPUS", "ignored.txt", "a.wav"].map(name => ({
      name, isFile: () => name !== "subdir.mp3",
    })),
  };
  const exports = {};
  vm.runInNewContext(code, { exports, require: name => ({ electron, "node:path": path, "node:fs": fs })[name] });
  exports.registerFileDialogs(new Set([".wav", ".mp3", ".ogg", ".ogx", ".opus"]));
  return { handlers, calls, folder, saved };
}

test("all six pickers cancel without saving, with or without a focused window", async () => {
  for (const win of [null, { id: 1 }]) {
    const { handlers, calls, saved } = fixture(win, { canceled: true, filePaths: [] });
    assert.equal(handlers.size, 6);
    for (const open of handlers.values()) {
      assert.equal(await open(), null);
      const args = calls.at(-1);
      assert.equal(args.length, win ? 2 : 1);
      if (win) assert.equal(args[0], win);
    }
    assert.equal(saved.length, 0);
  }
});

test("native selection preserves single and multiple paths, filters and folder history", async () => {
  const paths = [path.resolve("fixtures/audio"), "second"];
  const { handlers, calls, saved, folder } = fixture(null, { canceled: false, filePaths: paths });
  for (const [kind, ext] of [["package", ["abk"]], ["epub", ["epub"]], ["audio", ["wav", "mp3", "ogg", "ogx"]]]) {
    assert.equal(await handlers.get(`dialog:pick-${kind}`)(), paths[0]);
    assert.deepEqual([...calls.at(-1)[0].filters[0].extensions], ext);
  }
  assert.equal(await handlers.get("dialog:pick-audio-files")(), paths);
  assert.equal(await handlers.get("dialog:pick-folder")(), paths[0]);
  const files = await handlers.get("dialog:pick-audio-folder-files")();
  assert.deepEqual([...files], [path.join(folder, "a.wav"), path.join(folder, "b.OPUS")]);
  assert.equal(calls.at(-1)[0].defaultPath, path.dirname(folder));
  assert.equal(saved[0].audioFolderParentPath, path.dirname(folder));
});
