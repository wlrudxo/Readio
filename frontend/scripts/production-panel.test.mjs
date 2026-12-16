import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import { parse, compileScript } from "@vue/compiler-sfc";
import * as vue from "vue";
import { renderToString } from "vue/server-renderer";

const defaults = JSON.parse(readFileSync(new URL("../../shared/tts_defaults.json", import.meta.url), "utf8"));

function component(name, { inlineTemplate = false, fetchJson = async () => ({ items: [] }) } = {}) {
  const url = new URL(`../src/renderer/components/viewer/${name}.vue`, import.meta.url);
  const { descriptor } = parse(readFileSync(url, "utf8"));
  const script = compileScript(descriptor, { id: name, inlineTemplate });
  const code = ts.transpileModule(script.content, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
  }).outputText;
  const require = createRequire(url);
  const exports = {};
  vm.runInNewContext(code, { exports, Error, console: { ...console, error() {} }, require: (id) => {
    if (id.endsWith("/i18n")) return i18n;
    if (id === "vue" && !inlineTemplate) return { ...vue, watch() {}, onMounted() {}, onBeforeUnmount() {} };
    if (id.endsWith("/ViewerPanelSection.vue") && inlineTemplate) return { __esModule: true, default: component("ViewerPanelSection", { inlineTemplate }) };
    if (id.endsWith(".vue")) return {};
    if (id.endsWith("useProductionCharacterCast")) return { useProductionCharacterCast: () => ({}) };
    if (id.endsWith("useProductionTtsRules")) return { useProductionTtsRules: () => ({}) };
    if (id.endsWith("/api")) return { fetchJson };
    if (id.endsWith("/electronBridge")) return { localAudioUrl: (path) => path };
    if (id.endsWith("/ttsStreamJob") || id.endsWith("/ttsRequest")) return {};
    if (id.endsWith("/ttsModels")) return { getTtsModel: () => ({ label: "RF" }) };
    if (id.endsWith("/appSettingsStore")) return { useAppSettingsStore: () => ({ appSettings: { tts: defaults } }) };
    if (id.endsWith("/toastStore")) return { useToastStore: () => ({ pushToast() {} }) };
    return require(id);
  } });
  return exports.default;
}

function setup(name, options) {
  const events = [];
  const props = vue.reactive({ bookId: "fixture", chapterRanges: [], loadingChapterRanges: false, chapterRangesError: "" });
  const state = component(name, options).setup(props, {
    expose() {}, emit: (...args) => events.push(args),
  });
  return { state, events, props };
}

test("force regeneration preserves the chosen chapter or manual range; empty filters do not regenerate the book", () => {
  const { state, events, props } = setup("ViewerWorkspaceTabProduction");
  state.rubySettingsReady.value = true;
  props.chapterRanges = [{ chapter_uid: "chapter-2", start_segment_no: 28, end_segment_no: 142 }];
  state.batchChapterUid.value = "chapter-2";
  state.batchForceFullRange.value = true;
  state.emitBatchGenerate();
  assert.equal(events[0][1].chapterUid, "chapter-2");
  assert.equal(events[0][1].includeUnprocessed, false);
  state.batchChapterUid.value = "";
  state.batchStartSegmentNo.value = 50;
  state.batchEndSegmentNo.value = 60;
  state.emitBatchGenerate();
  assert.equal(events[1][1].startSegmentNo, 50);
  assert.equal(events[1][1].endSegmentNo, 60);
  state.batchForceFullRange.value = false;
  state.batchIncludeUnprocessed.value = false;
  state.batchIncludeNeedsRegen.value = false;
  state.emitBatchGenerate();
  assert.equal(events.length, 2);
  state.batchForceFullRange.value = true;
  state.batchStartSegmentNo.value = 61;
  state.emitBatchGenerate();
  assert.equal(events.length, 2);
  state.batchStartSegmentNo.value = 50;
  state.rubySettingsReady.value = false;
  state.emitBatchGenerate();
  assert.equal(events.length, 2);
});

test("chapter lookup failure blocks generation and refreshed parent props restore selection", () => {
  const { state, events, props } = setup("ViewerWorkspaceTabProduction");
  state.rubySettingsReady.value = true;
  props.chapterRangesError = "chapter contract failed";
  assert.equal(state.chapterRangesError.value, "chapter contract failed");
  state.emitBatchGenerate();
  assert.equal(events.length, 0);
  props.chapterRangesError = "";
  props.chapterRanges = [{ chapter_uid: "chapter-2" }];
  state.batchChapterUid.value = "chapter-2";
  state.emitBatchGenerate();
  assert.equal(events[0][1].chapterUid, "chapter-2");
});

test("force regeneration leaves the rendered chapter select and manual range editable", async () => {
  const props = { collapsed: false, advancedCollapsed: false, batchForceFullRange: true,
    batchChapterUid: "", batchStartSegmentNo: null, batchEndSegmentNo: null, chapterRanges: [],
    settingsReady: true, generating: false,
    batchIncludeUnprocessed: true, batchIncludeNeedsRegen: true, batchIncludeVoiceChanged: false,
    batchIncludeTtsChanged: false, batchIncludeCharacterChanged: false, batchIncludeGenerationSettingsChanged: false };
  const html = await renderToString(vue.createSSRApp(component("ViewerProductionBatchGenerateSection", { inlineTemplate: true }), props));
  assert.doesNotMatch(html.match(/<select\b[^>]*>/)[0], /disabled/);
  for (const input of html.matchAll(/<input\b[^>]*type="number"[^>]*>/g)) assert.doesNotMatch(input[0], /disabled/);
});

test("ruby autosave preserves corrections and restores the saved checkbox after a write failure", async () => {
  let fail = false;
  const { state, events } = setup("ViewerRubySettings", { fetchJson: async (_url, request) => {
    if (fail) throw new Error("write failed");
    return JSON.parse(request.body);
  } });
  const corrections = [{ base: "交換", reading_raw: "チエンジ", reading: "チェンジ" }];
  state.settings.value = { enabled: false, corrections };
  await state.updateEnabled({ target: { checked: true } });
  assert.equal(state.settings.value.enabled, true);
  assert.equal(JSON.stringify(state.settings.value.corrections), JSON.stringify(corrections));
  assert.equal(events.filter(([name]) => name === "saved").length, 1);
  fail = true;
  const input = { checked: false };
  await state.updateEnabled({ target: input });
  assert.equal(input.checked, true);
  assert.equal(state.settings.value.enabled, true);
  assert.equal(events.filter(([name]) => name === "saved").length, 1);
});
