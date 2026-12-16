import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import * as vue from "vue";

const url = new URL("../src/renderer/lib/listeningState.ts", import.meta.url);
const code = ts.transpileModule(readFileSync(url, "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const tick = () => new Promise(resolve => setImmediate(resolve));

function fixture(windows = []) {
  const calls = [];
  const exports = {};
  class FixedDate extends Date {
    constructor(...args) { super(...(args.length ? args : ["2026-10-23T00:00:00.123Z"])); }
    static now() { return Date.parse("2026-10-23T00:00:00.123Z"); }
  }
  vm.runInNewContext(code, {
    exports, Date: FixedDate, Error,
    window: { addEventListener() {}, BroadcastChannel: class {
      constructor() { windows.push(this); }
      postMessage(data) { for (const other of windows) if (other !== this) other.onmessage({ data }); }
    } }, document: { addEventListener() {} },
    require: (name) => name.endsWith("/i18n") ? i18n : name === "vue" ? vue : { fetchJson(path, options) {
      let resolve, reject;
      const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
      calls.push({ path, options, body: options?.body ? JSON.parse(options.body) : null, resolve, reject });
      return promise;
    } },
  });
  return { ...exports, calls };
}

test("same-millisecond writes serialize and an old reply cannot revert the latest optimistic position", async () => {
  const app = fixture();
  const first = app.saveListeningRecord("book", "playback/position", { segment_uid: "old" });
  await tick();
  const second = app.saveListeningRecord("book", "playback/position", { segment_uid: "new" });
  await tick();
  assert.equal(app.calls.length, 1);
  app.calls[0].resolve({ record: { segment_uid: "old" } });
  await first;
  await tick();
  assert.equal(app.getListeningRecord("book", "playback/position").segment_uid, "new");
  assert.equal(app.calls.length, 2);
  assert.ok(app.calls[0].body.updated_at < app.calls[1].body.updated_at);
  app.calls[1].resolve({ record: { segment_uid: "new" } });
  await second;
  assert.equal(app.getListeningRecord("book", "playback/position").segment_uid, "new");
});

test("package and studio aliases share a queue while different records can write independently", async () => {
  const app = fixture();
  const first = app.saveListeningRecord("book", "playback/position", { segment_uid: "old" });
  const second = app.saveListeningRecord("package:book", "playback/position", { segment_uid: "new" });
  const independent = app.saveListeningRecord("book", "settings/player", { speed: 1.2 });
  await tick();
  assert.equal(app.calls.length, 2);
  assert.ok(app.calls.every(call => !call.path.includes("package")));
  app.calls[0].resolve({ record: { segment_uid: "old" } });
  app.calls[1].resolve({ record: { speed: 1.2 } });
  await Promise.all([first, independent]);
  await tick();
  assert.equal(app.calls.length, 3);
  app.calls[2].resolve({ record: { segment_uid: "new" } });
  await second;
  assert.equal(app.getListeningRecord("book", "playback/position").segment_uid, "new");
  assert.equal(app.getListeningRecord("package:book", "playback/position").segment_uid, "new");
});

test("sync waits for pending failure, retries it, then publishes cloud state", async () => {
  const app = fixture();
  const saving = app.saveListeningRecord("book", "playback/position", { segment_uid: "new" });
  const failure = assert.rejects(saving, /offline/);
  const sync = app.syncListeningState();
  await tick();
  app.calls[0].reject(new Error("offline"));
  await failure;
  await tick();
  assert.equal(app.calls.length, 2);
  assert.equal(app.calls[1].options.method, "PUT");
  assert.deepEqual(app.calls[1].body, app.calls[0].body);
  app.calls[1].resolve({ record: { segment_uid: "new" } });
  await tick();
  assert.equal(app.calls[2].path, "/listening/sync");
  app.calls[2].resolve({ status: "synced", changed_book_ids: ["book"] });
  await tick();
  assert.equal(app.calls[3].path, "/books/book/listening-state");
  app.calls[3].resolve({ records: {} });
  await sync;
  assert.equal(app.syncStatus.value, "synced");
  assert.equal(app.listeningSaveError.value, "");
});

test("a failed old write cannot survive a newer delete or mutable caller value", async () => {
  const app = fixture();
  const value = { segment_uid: "old" };
  const saving = app.saveListeningRecord("book", "playback/position", value);
  value.segment_uid = "mutated";
  const failure = assert.rejects(saving, /offline/);
  await tick();
  assert.equal(app.calls[0].body.value.segment_uid, "old");
  const deleted = app.saveListeningRecord("book", "playback/position", {}, { deleted: true });
  app.calls[0].reject(new Error("offline"));
  await failure;
  await tick();
  assert.ok(app.calls[1].body.updated_at > app.calls[0].body.updated_at);
  app.calls[1].resolve({ record: null });
  await deleted;
  const sync = app.syncListeningState();
  await tick();
  assert.equal(app.calls[2].path, "/listening/sync");
  app.calls[2].resolve({ status: "synced", changed_book_ids: [] });
  await sync;
  assert.equal(app.calls.length, 3);
  assert.equal(app.syncStatus.value, "synced");
  assert.equal(app.getListeningRecord("book", "playback/position"), null);
});

test("a retry failure leaves the error visible and blocks cloud publishing", async () => {
  const app = fixture();
  const saving = app.saveListeningRecord("book", "playback/position", { segment_uid: "new" });
  const failure = assert.rejects(saving, /offline/);
  await tick();
  app.calls[0].reject(new Error("offline"));
  await failure;
  const sync = app.syncListeningState();
  await tick();
  app.calls[1].reject(new Error("still offline"));
  await sync;
  assert.equal(app.syncStatus.value, "error");
  assert.equal(app.calls.length, 2);
  assert.equal(app.listeningSaveError.value, "still offline");
});

for (const failure of ["request", "sync"]) {
  test(`a failed position choice stays available for retry (${failure})`, async () => {
    const app = fixture();
    const conflict = { book_id: "book", kind: "reading", value: { segment_uid: "remote" }, updated_at: "2026-12-01T00:00:00Z" };
    app.positionConflicts.value = [conflict];
    const choice = app.choosePosition(app.positionConflicts.value[0], "cloud");
    if (failure === "request") app.calls[0].reject(new Error("offline"));
    else app.calls[0].resolve({ status: "error", message: "offline", changed_book_ids: [] });
    await assert.rejects(choice, /offline/);
    assert.equal(app.positionConflicts.value.length, 1);
    assert.equal(app.getListeningRecord("book", "reading/current"), null);
    const retry = app.choosePosition(app.positionConflicts.value[0], "cloud");
    app.calls[1].resolve({ status: "synced", conflicts: [], records: { "reading/current": conflict.value }, changed_book_ids: [] });
    await retry;
    assert.equal(app.positionConflicts.value.length, 0);
    assert.equal(app.getListeningRecord("book", "reading/current").segment_uid, "remote");
  });
}

test("an edit after loading a clock-ahead position advances that record only", async () => {
  const app = fixture();
  const loading = app.loadListeningState("book");
  await tick();
  app.calls[0].resolve({ status: "synced", changed_book_ids: [] });
  await tick();
  const remote = "2026-10-23T00:05:00.123999+00:00";
  app.calls[1].resolve({ records: { "reading/current": { segment_uid: "old", updated_at: remote } } });
  await loading;
  const next = app.saveListeningRecord("book", "reading/current", { segment_uid: "new" });
  const other = app.saveListeningRecord("other", "reading/current", { segment_uid: "first" });
  await tick();
  assert.ok(Date.parse(app.calls[2].body.updated_at) > Date.parse(remote));
  assert.ok(Date.parse(app.calls[3].body.updated_at) < Date.parse(remote));
  for (const call of app.calls.slice(2)) call.resolve({ record: call.body.value });
  await Promise.all([next, other]);
});

test("cloud choice refreshes loaded Studio and package records in the POST response", async () => {
  const app = fixture();
  for (const id of ["book", "package:book"]) {
    const save = app.saveListeningRecord(id, "reading/current", { segment_uid: "local" });
    await tick();
    app.calls.at(-1).resolve({ record: { segment_uid: "local" } });
    await save;
  }
  const conflict = { book_id: "book", kind: "reading", value: { segment_uid: "cloud" }, updated_at: "2026-12-01T00:00:00Z" };
  const choice = app.choosePosition(conflict, "cloud");
  app.calls[2].resolve({ status: "synced", conflicts: [], changed_book_ids: ["book"], records: { "reading/current": conflict.value } });
  await choice;
  assert.equal(app.calls.length, 3);
  for (const id of ["book", "package:book"]) assert.equal(app.getListeningRecord(id, "reading/current").segment_uid, "cloud");
});

test("pending playback writes precede the choice, and later movement advances past the choice", async () => {
  const app = fixture();
  const key = "playback/position";
  const conflict = { book_id: "book", kind: "playback", value: { segment_uid: "cloud" }, updated_at: "2026-12-01T00:00:00Z" };
  const pending = app.saveListeningRecord("package:book", key, { segment_uid: "before" });
  const choice = app.choosePosition(conflict, "cloud");
  const moved = app.saveListeningRecord("book", key, { segment_uid: "after" });
  await tick();
  assert.deepEqual(app.calls.map(call => call.options.method), ["PUT"]);
  app.calls[0].resolve({ record: app.calls[0].body.value });
  await pending;
  await tick();
  assert.equal(app.calls[1].path, "/listening/position-choice");
  const stamp = "2026-12-01T00:00:00.000001+00:00";
  app.calls[1].resolve({ status: "synced", changed_book_ids: [], records: { [key]: { ...conflict.value, updated_at: stamp } } });
  await choice;
  await tick();
  assert.equal(app.calls[2].body.value.segment_uid, "after");
  assert.ok(Date.parse(app.calls[2].body.updated_at) > Date.parse(stamp));
  app.calls[2].resolve({ record: app.calls[2].body.value });
  await moved;
  assert.equal(app.getListeningRecord("package:book", key).segment_uid, "after");
});

test("only changed cached books refresh, once per shared ID, including another window's edits", async () => {
  const windows = [];
  const app = fixture(windows);
  const other = fixture(windows);
  const key = "reading/current";
  for (const [window, id] of [[app, "book"], [app, "package:book"], [app, "same"], [app, "local"], [other, "local"]]) {
    const save = window.saveListeningRecord(id, key, { segment_uid: "old" });
    await tick();
    window.calls.at(-1).resolve({ record: { segment_uid: "old" } });
    await save;
  }
  const sync = app.syncListeningState();
  await tick();
  app.calls.at(-1).resolve({ status: "synced", changed_book_ids: ["book", "not-loaded"] });
  await tick();
  const reads = app.calls.filter(call => !call.options);
  assert.deepEqual(reads.map(call => call.path).sort(), ["/books/book/listening-state", "/books/local/listening-state"]);
  for (const read of reads) read.resolve({ records: read.path.includes("/local/") ? { [key]: { segment_uid: "new" } } : {} });
  await sync;
  assert.equal(app.getListeningRecord("package:book", key), null);
  assert.equal(app.getListeningRecord("book", key), null);
  assert.equal(app.getListeningRecord("local", key).segment_uid, "new");
  assert.equal(app.getListeningRecord("same", key).segment_uid, "old");
});
