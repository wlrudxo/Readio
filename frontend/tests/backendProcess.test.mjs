import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

function fixture() {
  const source = readFileSync(new URL("../src/electron/main.ts", import.meta.url), "utf8");
  const ast = ts.createSourceFile("main.ts", source, ts.ScriptTarget.Latest, true);
  const names = new Set(["ensureBackendRunning", "stopBackend"]);
  const functions = ast.statements.filter(node => ts.isFunctionDeclaration(node) && names.has(node.name?.text));
  assert.equal(functions.length, names.size);
  const code = ts.transpileModule(functions.map(node => node.getText(ast)).join("\n"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  let kills = 0;
  child.kill = () => { kills++; };
  const logs = [];
  const context = vm.createContext({
    backendProcess: null, backendPythonPath: "fixture/python.exe", repoRoot: "fixture", backendPort: "8710",
    fs: { existsSync: () => true }, spawn: () => child,
    isBackendHealthy: async () => false, waitForBackend: async () => true,
    appendBackendLog: message => logs.push(message),
  });
  vm.runInContext(code, context);
  return { context, child, logs, kills: () => kills };
}

test("backend spawn error is logged and releases the failed process reference", async () => {
  const { context, child, logs, kills } = fixture();
  await context.ensureBackendRunning();
  assert.doesNotThrow(() => child.emit("error", new Error("synthetic EACCES")));
  assert.equal(context.backendProcess, null);
  assert.ok(logs.some(message => message.includes("synthetic EACCES")));
  context.stopBackend();
  assert.equal(kills(), 0);
});

test("successful backend keeps output forwarding and shutdown behavior", async () => {
  const { context, child, logs, kills } = fixture();
  await context.ensureBackendRunning();
  assert.equal(context.backendProcess, child);
  child.stdout.emit("data", Buffer.from("output"));
  child.stderr.emit("data", Buffer.from("diagnostic"));
  assert.ok(logs.includes("output") && logs.includes("diagnostic"));
  context.stopBackend();
  assert.equal(kills(), 1);
  assert.equal(context.backendProcess, null);
  child.emit("exit", 0, null);
  assert.ok(logs.some(message => message.includes("exited code=0")));
});

test("an error on a started child retains the handle for shutdown", async () => {
  const { context, child, kills } = fixture();
  child.pid = 123;
  await context.ensureBackendRunning();
  child.emit("error", new Error("synthetic kill failure"));
  assert.equal(context.backendProcess, child);
  context.stopBackend();
  assert.equal(kills(), 1);
});
