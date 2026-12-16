import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import test from "node:test";
import { build } from "esbuild";
import { fileURLToPath, pathToFileURL } from "node:url";
import { mkdir, writeFile, unlink } from "node:fs/promises";

const root = fileURLToPath(new URL("../", import.meta.url));
let session = 0;

async function renderer(records) {
  globalThis.window = { addEventListener() {}, BroadcastChannel: class { postMessage() {} } };
  globalThis.document = { addEventListener() {}, createElement() { return {}; }, hidden: false };
  const writes = [];
  globalThis.fetch = async (url, init = {}) => {
    if (init.method === "PUT") {
      const key = decodeURIComponent(url.split("/listening-state/")[1]);
      const body = JSON.parse(init.body);
      const record = body.deleted ? null : { ...body.value, updated_at: body.updated_at };
      if (record) records[key] = record;
      else delete records[key];
      writes.push({ key, ...body });
      return Response.json({ record });
    }
    if (url.endsWith("/listening/sync")) return Response.json({ status: "synced", conflicts: [], changed_book_ids: ["book"] });
    return Response.json({ records: structuredClone(records) });
  };
  const bundle = await build({
    stdin: { contents: `
      export { createPinia, setActivePinia } from 'pinia';
      export { computed, ref, nextTick, effectScope } from 'vue';
      export * from './src/renderer/lib/listeningState.ts';
      export * from './src/renderer/store/viewerProgressStore.ts';
      export * from './src/renderer/composables/useViewerReaderState.ts';
    `, resolveDir: root }, bundle: true, write: false, platform: "node", format: "esm", external: ["vue", "pinia"],
  });
  const directory = new URL("../.test-runs/", import.meta.url);
  await mkdir(directory, { recursive: true });
  const bundlePath = new URL(`readingSync-${session++}.mjs`, directory);
  await writeFile(bundlePath, bundle.outputFiles[0].text);
  let module;
  try { module = await import(pathToFileURL(fileURLToPath(bundlePath)).href); }
  finally { await unlink(bundlePath); }
  module.setActivePinia(module.createPinia());
  await module.loadListeningState("book");
  return { ...module, store: module.useViewerProgressStore(), writes };
}

const oldLayout = { path: "old.xhtml", segmentUid: "old", segmentNo: 1, updatedAt: "2026-01-01T00:00:00.000Z" };

function viewer(app, available = ["old", "cloud"]) {
  const scope = app.effectScope();
  const state = scope.run(() => app.useViewerReaderState({
    bookId: app.computed(() => "book"), viewerProgressStore: app.store,
    viewerSettings: app.ref({ theme: "paper", fontFamily: "default" }),
    resolveSegmentLocationByUid: uid => available.includes(uid) ? { path: `${uid}.xhtml`, segmentNo: uid === "old" ? 1 : 2 } : null,
    viewerPayloadOverride: app.computed(() => ({ book: { id: "book" }, chapters: [], spine_paths: ["old.xhtml", "cloud.xhtml"],
      spine_boundaries: {}, initial_navigation: { path: "old.xhtml", segment_no: 1, segment_uid: "old" } })),
  }));
  return { state, stop: () => scope.stop() };
}

test("new renderer session restores newer shared reading UID without changing playback", async () => {
  const playback = { segment_uid: "audio", offset_ms: 100 };
  const app = await renderer({ "reading/position": oldLayout, "reading/current": { segment_uid: "cloud", updated_at: "2026-02-01T00:00:00.000000+00:00" }, "playback/position": playback });
  const reader = viewer(app);
  assert.equal(reader.state.pendingNavigationTarget.value.segmentUid, "cloud");
  assert.equal(reader.state.pendingNavigationTarget.value.path, "cloud.xhtml");
  assert.deepEqual(app.getListeningRecord("book", "playback/position"), playback);
  assert.equal(app.writes.length, 0);
  reader.stop();
});

test("unresolved shared UID keeps the saved record and blocks position writes", async () => {
  const app = await renderer({ "reading/position": oldLayout, "reading/current": { segment_uid: "removed", updated_at: "2026-02-01T00:00:00Z" } });
  const reader = viewer(app);
  assert.equal(reader.state.readingRestoreError.value, i18n.t("readerState.savedSentenceMissingInThisVersion"));
  reader.state.persistReadingProgress("old.xhtml", 1, "old");
  assert.equal(app.getListeningRecord("book", "reading/current").segment_uid, "removed");
  assert.equal(app.writes.length, 0);
  reader.stop();
});

test("local reader move writes only UID to current and keeps playback unchanged", async () => {
  const app = await renderer({ "reading/position": oldLayout, "reading/current": { segment_uid: "old", updated_at: oldLayout.updatedAt }, "playback/position": { segment_uid: "audio", offset_ms: 100 } });
  app.store.updateBookProgress("book", { path: "cloud.xhtml", segmentNo: 2, segmentUid: "cloud" });
  await app.syncListeningState();
  assert.deepEqual(app.writes.find(write => write.key === "reading/current").value, { segment_uid: "cloud" });
  assert.equal(app.writes.some(write => write.key.startsWith("playback/")), false);
});

test("pending reading choice keeps the shared position intact", async () => {
  const app = await renderer({ "reading/position": oldLayout, "reading/current": { segment_uid: "old", updated_at: oldLayout.updatedAt } });
  app.positionConflicts.value = [{ book_id: "book", kind: "reading" }];
  app.store.updateBookProgress("book", { path: "cloud.xhtml", segmentNo: 2, segmentUid: "cloud" });
  assert.equal(app.getListeningRecord("book", "reading/current").segment_uid, "old");
  assert.equal(app.getListeningRecord("book", "reading/position").segmentUid, "old");
  await app.syncListeningState();
});

test("new shared reading on sync moves an already open reader by UID", async () => {
  const records = { "reading/position": oldLayout, "reading/current": { segment_uid: "old", updated_at: oldLayout.updatedAt } };
  const app = await renderer(records);
  const reader = viewer(app);
  assert.equal(reader.state.pendingNavigationTarget.value.segmentUid, "old");
  records["reading/current"] = { segment_uid: "cloud", updated_at: "2026-02-01T00:00:00Z" };
  await app.syncListeningState();
  await app.nextTick();
  assert.equal(reader.state.pendingNavigationTarget.value.segmentUid, "cloud");
  assert.equal(app.writes.length, 0);
  reader.stop();
});
