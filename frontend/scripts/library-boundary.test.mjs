import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import { parse, compileScript } from "@vue/compiler-sfc";
import * as vue from "vue";

const tick = () => new Promise(resolve => setImmediate(resolve));
const book = id => ({ id, title: `Synthetic ${id}`, source_kind: "project", can_produce: true });
const sections = name => ({ project: { order: [name], folders: [] }, package: { order: [], folders: [] } });
const compile = source => ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;

function fakeApi() {
  const calls = [];
  return { calls, fetchJson(path, options) {
    return new Promise((resolve, reject) => calls.push({ path, options, resolve, reject }));
  } };
}

function storeFixture() {
  const api = fakeApi();
  const exports = {};
  const code = compile(readFileSync(new URL("../src/renderer/store/libraryStore.ts", import.meta.url), "utf8"));
  vm.runInNewContext(code, {
    exports, AbortController, Error, TypeError, setTimeout, console: { error() {} },
    require: name => {
      if (name.endsWith("/i18n")) return i18n;
      if (name === "vue") return vue;
      if (name === "pinia") return { defineStore: (_id, setup) => setup };
      assert.equal(name, "../lib/api");
      return api;
    },
  });
  return { store: exports.useLibraryStore(), ...api };
}

function resolveLoad(calls, offset, name, remaining = []) {
  assert.equal(calls[offset].path, "/books?section=package");
  assert.equal(calls[offset + 1].path, "/library/folders");
  const item = { ...book(name), source_kind: "package", can_produce: false };
  calls[offset].resolve({ items: [item], remaining });
  calls[offset + 1].resolve({ sections: { ...sections("studio"), package: { order: [name], folders: [] } } });
}

test("only the most recent refresh may publish a catalog, layout or loading state", async () => {
  const { store, calls } = storeFixture();
  const initial = store.loadBooks("package");
  const afterEdit = store.loadBooks("package");
  const afterDelete = store.loadBooks("package");
  assert.equal(calls.length, 6);
  assert.ok(calls.slice(0, 4).every(call => call.options.signal.aborted));
  resolveLoad(calls, 2, "after-edit");
  await afterEdit;
  assert.equal(store.loading.value, true);
  assert.equal(store.books.value.length, 0);
  resolveLoad(calls, 4, "after-delete");
  await afterDelete;
  resolveLoad(calls, 0, "before-edit");
  await initial;
  assert.equal(store.books.value[0].id, "after-delete");
  assert.equal(store.layouts.value.package.order[0], "after-delete");
  assert.equal(store.loading.value, false);
});

test("a late catalog page cannot append books after a tab change", async () => {
  const { store, calls } = storeFixture();
  const first = store.loadBooks("package");
  resolveLoad(calls, 0, "first", ["second"]);
  await tick();
  assert.equal(calls[2].path, "/books/catalog/package");
  assert.equal(store.books.value[0].id, "first");
  const second = store.loadBooks("project");
  assert.ok(calls[2].options.signal.aborted);
  assert.equal(calls[3].path, "/books?section=project");
  calls[3].resolve({ items: [], remaining: [] });
  calls[4].resolve({ sections: sections("studio") });
  await second;
  calls[2].resolve({ items: [book("second")] });
  await first;
  assert.equal(store.books.value.length, 0);
  assert.equal(store.layouts.value.project.order[0], "studio");
  assert.equal(store.loading.value, false);
});

test("a failed refresh preserves both snapshots and a later request can recover", async () => {
  const { store, calls } = storeFixture();
  const initial = store.loadBooks("package");
  resolveLoad(calls, 0, "preserved");
  await initial;
  const beforeBooks = store.books.value;
  const beforeLayouts = store.layouts.value;
  const failed = store.loadBooks("package");
  calls[2].resolve({ items: [book("uncommitted")], remaining: [] });
  calls[3].reject(new Error("synthetic folder failure"));
  await failed;
  assert.equal(store.books.value, beforeBooks);
  assert.equal(store.layouts.value, beforeLayouts);
  assert.match(store.errorMessage.value, /synthetic folder failure/);
  assert.equal(store.loading.value, false);
  const next = store.loadBooks("package");
  calls[4].reject(new Error("synthetic books failure"));
  calls[5].resolve({ sections: sections("uncommitted") });
  await next;
  assert.equal(store.books.value, beforeBooks);
  assert.equal(store.layouts.value, beforeLayouts);
  assert.match(store.errorMessage.value, /synthetic books failure/);
  const recovery = store.loadBooks("package");
  assert.equal(store.loading.value, true);
  resolveLoad(calls, 6, "recovered");
  await recovery;
  assert.equal(store.books.value[0].id, "recovered");
  assert.equal(store.errorMessage.value, "");
});

function pageFixture(t) {
  const api = fakeApi();
  const url = new URL("../src/renderer/pages/LibraryPage.vue", import.meta.url);
  const { descriptor } = parse(readFileSync(url, "utf8"));
  const code = compile(compileScript(descriptor, { id: "LibraryBoundary" }).content);
  const exports = {};
  const require = createRequire(url);
  const refreshes = [];
  const store = vue.reactive({
    books: [book("A"), book("B")], layouts: sections("A"), loading: false, errorMessage: "",
    progressPending: 0, viewMode: "grid", scrollAnchors: new Map(), cancelLoad() {},
    loadBooks: async section => { refreshes.push(section); },
  });
  const unmounts = [];
  vm.runInNewContext(code, {
    exports, Error, console: { error() {} },
    window: { localStorage: { getItem: () => null }, removeEventListener() {}, cancelAnimationFrame() {} },
    require: name => {
      if (name.endsWith("/i18n")) return i18n;
      if (name === "vue") return { ...vue, onMounted() {}, onUnmounted: callback => unmounts.push(callback) };
      if (name === "pinia") return { storeToRefs: vue.toRefs };
      if (name === "vue-router") return { useRoute: () => ({ query: {} }), useRouter: () => ({}) };
      if (name.endsWith(".vue")) return {};
      if (name.endsWith("/api")) return api;
      if (name.endsWith("/librarySections")) return { LIBRARY_SECTIONS: [], librarySectionForTab: () => ({ sourceKind: "project" }) };
      if (name.endsWith("/libraryStore")) return { useLibraryStore: () => store };
      if (name.endsWith("/appSettingsStore")) return { useAppSettingsStore: () => ({ appSettings: {} }) };
      if (name.endsWith("/uiStore")) return { useUiStore: () => vue.reactive({ isSidebarCollapsed: false }) };
      if (name.endsWith("/confirmStore")) return { useConfirmStore: () => ({}) };
      if (name.endsWith("/toastStore")) return { useToastStore: () => ({ pushToast() {} }) };
      if (name.endsWith("/useHoverTooltip")) return { useHoverTooltip: () => ({ hideTooltip() {} }) };
      if (name.endsWith("/electronBridge") || name.endsWith("/ttsStreamJob") || name.endsWith("/useViewerDocument")) return {};
      return require(name);
    },
  });
  const scope = vue.effectScope();
  t.after(() => scope.stop());
  const state = scope.run(() => exports.default.setup({}, { expose() {} }));
  return { state, store, refreshes, calls: api.calls, unmount: () => unmounts.forEach(callback => callback()) };
}

test("reopening the same book rejects the earlier metadata response and completion", async t => {
  const { state, calls } = pageFixture(t);
  const first = state.showMetadata(book("A"));
  state.metadataDialogBook.value = null;
  const second = state.showMetadata(book("A"));
  calls[0].resolve({ segmentation: { status: "stale" } });
  await first;
  assert.equal(state.metadataSegmentation.value, null);
  assert.equal(state.metadataSegmentationLoading.value, true);
  calls[1].resolve({ segmentation: { status: "current" } });
  await second;
  assert.equal(state.metadataSegmentation.value.status, "current");
  assert.equal(state.metadataSegmentationLoading.value, false);
});

test("an old metadata response cannot overwrite a newer completed view of the same book", async t => {
  const { state, calls } = pageFixture(t);
  const first = state.showMetadata(book("A"));
  const second = state.showMetadata(book("A"));
  calls[1].resolve({ segmentation: { status: "current" } });
  await second;
  calls[0].resolve({ segmentation: { status: "stale" } });
  await first;
  assert.equal(state.metadataSegmentation.value.status, "current");
});

test("stale metadata failure does not release the current request's loading state", async t => {
  const { state, calls } = pageFixture(t);
  const first = state.showMetadata(book("A"));
  const second = state.showMetadata(book("A"));
  calls[0].reject(new Error("synthetic old request failure"));
  await first;
  assert.equal(state.metadataSegmentationLoading.value, true);
  calls[1].reject(new Error("synthetic current request failure"));
  await second;
  assert.equal(state.metadataSegmentation.value, null);
  assert.equal(state.metadataSegmentationLoading.value, false);
});

test("closed and different-book metadata views ignore earlier responses", async t => {
  const { state, calls } = pageFixture(t);
  const first = state.showMetadata(book("A"));
  const second = state.showMetadata(book("B"));
  calls[0].resolve({ segmentation: { status: "stale" } });
  await first;
  assert.equal(state.metadataSegmentation.value, null);
  assert.equal(state.metadataSegmentationLoading.value, true);
  state.metadataDialogBook.value = null;
  calls[1].resolve({ segmentation: { status: "current" } });
  await second;
  assert.equal(state.metadataSegmentation.value, null);
});

test("metadata completion after unmount cannot publish state", async t => {
  const { state, calls, unmount } = pageFixture(t);
  const request = state.showMetadata(book("A"));
  unmount();
  calls[0].resolve({ segmentation: { status: "current" } });
  await request;
  assert.equal(state.metadataSegmentation.value, null);
});

test("delete failure preserves the shelf and releases busy state without refreshing", async t => {
  const { state, store, calls, refreshes } = pageFixture(t);
  const beforeBooks = store.books;
  const beforeLayouts = store.layouts;
  const request = state.deleteBook(book("A"));
  assert.equal(state.deleting.value, true);
  assert.equal(calls[0].path, "/books/A");
  assert.equal(calls[0].options.method, "DELETE");
  calls[0].reject(new Error("synthetic delete failure"));
  await request;
  assert.equal(store.books, beforeBooks);
  assert.equal(store.layouts, beforeLayouts);
  assert.equal(refreshes.length, 0);
  assert.match(state.errorMessage.value, /synthetic delete failure/);
  assert.equal(state.deleting.value, false);
});

test("delete refreshes only after the captured target succeeds", async t => {
  const { state, calls, refreshes } = pageFixture(t);
  const request = state.deleteBook(book("A"));
  state.contextMenu.value.book = book("B");
  assert.equal(refreshes.length, 0);
  calls[0].resolve({ deleted: true });
  await request;
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, "/books/A");
  assert.equal(refreshes.length, 1);
  assert.equal(refreshes[0], "project");
  assert.equal(state.deleting.value, false);
});
