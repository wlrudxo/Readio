import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import * as vue from "vue";

const tick = () => new Promise(resolve => setImmediate(resolve));

function load(file, mocks, globals = {}) {
  const source = readFileSync(new URL(`../src/renderer/${file}.ts`, import.meta.url), "utf8");
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, {
    exports, crypto, URLSearchParams, require: key => key.endsWith("/i18n") ? i18n : mocks[key], console: { error() {} },
    window: { setTimeout() {}, clearTimeout() {} }, ...globals,
  });
  return exports;
}

class HTMLInputElement {}

function editors(fetchJson) {
  const book = vue.ref("a");
  const unmount = [];
  const mocks = {
    vue: { ...vue, onBeforeUnmount: cb => unmount.push(cb) },
    "../../lib/api": { fetchJson },
  };
  const cast = load("components/viewer/useProductionCharacterCast", mocks, { HTMLInputElement }).useProductionCharacterCast(() => book.value);
  const ruleModule = load("components/viewer/useProductionTtsRules", mocks);
  const rules = ruleModule.useProductionTtsRules(() => book.value);
  return { book, cast, rules, ruleModule, unmount: () => unmount.forEach(cb => cb()) };
}

test("failed or stale cast and combined rule reads cannot replace the stored lists", async () => {
  const puts = [];
  const pending = [];
  const { book, cast, rules } = editors(async (url, options) => {
    if (url.endsWith("speaker-labels")) return { items: [] };
    if (options?.method === "PUT") {
      puts.push(url);
      return JSON.parse(options.body);
    }
    const request = Promise.withResolvers();
    pending.push(request);
    return request.promise;
  });
  function edit() {
    cast.addCharacter();
    rules.addTtsRule("project", "literal");
    rules.removeTtsRule("missing");
  }
  edit();
  pending.splice(0).forEach(r => r.reject(Error("offline")));
  await tick();
  edit();
  assert.equal(cast.audiobookMessage.value, i18n.t("productionCharacterCast.castLoadFailed"));
  assert.equal(rules.ttsRulesMessage.value, i18n.t("productionTtsRules.readingRulesLoadFailed"));
  assert.equal(puts.length, 0);
  assert.equal(cast.audiobookCharacters.value.length + rules.ttsRules.value.length, 0);
  const retry = Promise.all([cast.loadAudiobookCharacters(), rules.loadTtsRules()]);
  book.value = "b";
  pending.splice(2).forEach(r => r.resolve({ items: [] }));
  await tick();
  pending.forEach(r => r.resolve({ items: [{ speaker_key: "old", pattern: "old" }] }));
  await retry;
  assert.equal(cast.audiobookCharacters.value.length, 1);
  assert.equal(rules.ttsRules.value.length, 0);
  edit();
  assert.deepEqual(puts, ["/books/b/character-cast", "/books/b/tts-rules/combined"]);
});

function viewer({ plan, confirm = async () => true, lines = [], ruleModule = { waitForTtsRulesSave: async () => true } }) {
  const book = vue.ref("a");
  const requests = [];
  const progress = [];
  const refreshed = [];
  const plans = [];
  const jobs = {
    startJob: () => "id", updateJob: (_, event) => progress.push(event),
    cancelJob: (_, completed) => progress.push({ cancelled: completed }),
    finishJob: (_, detail) => progress.push({ finish: detail }),
    failJob: (_, detail) => progress.push({ fail: detail }),
  };
  const mocks = {
    "../components/viewer/useProductionTtsRules": ruleModule,
    vue, "../lib/ttsModels": { getTtsModel: () => ({ label: "RF40" }) },
    "../store/confirmStore": { useConfirmStore: () => ({ openConfirm: confirm }) },
    "../store/toastStore": { useToastStore: () => ({ pushToast() {} }) },
    "../lib/readerLocation": { normalizeViewerSegmentNo: n => n },
    "../lib/ttsRequest": load("lib/ttsRequest", {}),
    "../lib/api": { fetchJson: async url => {
      if (!url.endsWith("/plan")) return { items: [] };
      plans.push(url);
      return plan;
    } },
    "../store/ttsProgressStore": { useTtsProgressStore: () => jobs },
    "./api": { apiUrl: url => url },
  };
  mocks["../lib/ttsStreamJob"] = load("lib/ttsStreamJob", mocks, {
    TextDecoder,
    fetch: async (url, options) => {
      requests.push([url, JSON.parse(options.body)]);
      return new Response(lines.map(line => JSON.stringify(line)).join("\n"));
    },
  });
  const segments = load("composables/useViewerSegments", mocks).useViewerSegments({
    bookId: book, ttsStatusEnabled: vue.ref(true), segmentStatusEnabled: vue.ref(true),
    onGenerated: () => refreshed.push(book.value),
    ttsSettings: vue.ref({ seedBase: 0, numSteps: 40 }), onSegmentsChanged() {}, onSelectionChanged() {},
  });
  return { book, requests, progress, segments, refreshed, plans };
}

const selection = { target_segment_nos: [2], target_segment_uids: { 2: "second" } };

test("switching books during planning or confirmation never posts the old selection", async () => {
  for (const phase of ["plan", "confirmation"]) {
    const pending = Promise.withResolvers();
    let confirmed = false;
    const { book, segments, requests } = viewer({
      plan: phase === "plan" ? pending.promise : selection,
      confirm: () => { confirmed = true; return pending.promise; },
    });
    const running = segments.generateTtsRange({});
    await tick();
    book.value = "b";
    pending.resolve(phase === "plan" ? selection : true);
    await running;
    assert.equal(confirmed, phase === "confirmation");
    assert.equal(requests.length, 0);
  }
});

test("generation carries the selected UID for both menu and range requests", async () => {
  const { segments, requests } = viewer({ plan: selection, lines: [{ type: "complete", result: { selected_count: 1 } }] });
  await segments.generateTtsRange({});
  await segments.generateSelectedTtsSegment({ segmentNo: 2, segmentUid: "second" });
  await segments.generateSelectedTtsSegment({ segmentNo: 2, segmentUid: null });
  assert.equal(requests.length, 2);
  for (const [url, body] of requests) {
    assert.equal(url, "/books/a/generate/stream");
    assert.equal(body.seed_base, 0);
    assert.deepEqual(body.segment_nos, [2]);
    assert.deepEqual(body.segment_uids, { 2: "second" });
  }
  await segments.generateSelectedTtsSegment({ segmentNo: 2, segmentUid: "second", useRandomSeed: true });
  const randomSeed = requests.at(-1)[1].seed_base;
  assert.ok(Number.isInteger(randomSeed) && randomSeed >= 0 && randomSeed < 2147483647);
});

test("partial cancellation preserves actual counts and EOF without result fails and reloads", async () => {
  for (const [total, count] of [[1, 0], [20, 8], [20, 20]]) {
    const numbers = Array.from({ length: total }, (_, i) => i + 1);
    const plan = { target_segment_nos: numbers, target_segment_uids: Object.fromEntries(numbers.map(n => [n, String(n)])) };
    const lines = [
      { type: "progress", current: count, total },
      { type: "complete", result: { selected_count: count, synthesized_count: count, cancelled: count < total } },
    ];
    const { segments, progress } = viewer({ plan, lines });
    if (total === 1) await segments.generateSelectedTtsSegment({ segmentNo: 1, segmentUid: "1" });
    else await segments.generateTtsRange({});
    if (count < total) {
      assert.equal(progress.at(-1).cancelled, count);
      assert.ok(progress.every(event => !event.finish && event.completed !== total));
    } else assert.equal(progress.at(-1).finish, i18n.t("segments.segmentsGenerated", 20));
  }
  for (const end of [[], [{ type: "error", message: "history failed" }]]) {
    const { segments, progress, refreshed } = viewer({
      plan: selection, lines: [{ type: "progress", current: 1, total: 3 }, ...end],
    });
    await segments.generateTtsRange({});
    assert.ok(progress.at(-1).fail);
    assert.deepEqual(refreshed, ["a"]);
  }
});

test("HTTP cancellation failure re-enables stop and a cancelled job never plays success audio", async () => {
  let sounds = 0;
  const mocks = {
    vue, pinia: { defineStore: (_, create) => create },
    "../lib/completionSound": { playCompletionSound: () => sounds++ },
    "./appSettingsStore": { useAppSettingsStore: () => ({ appSettings: { completionSoundEnabled: true } }) },
  };
  const store = load("store/ttsProgressStore", mocks).useTtsProgressStore();
  const id = store.startJob({ title: "test", total: 20 });
  const host = readFileSync(new URL("../src/renderer/components/layout/GlobalTtsProgressHost.vue", import.meta.url), "utf8");
  const code = ts.transpileModule("export " + host.slice(host.indexOf("async function cancelJob"), host.indexOf("</script>")), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, t: i18n.t, progressStore: store, apiUrl: u => u, fetch: async () => new Response(null, { status: 409 }) });
  await exports.cancelJob(id, "/cancel");
  assert.equal(store.activeJobs.value[0].cancelling, false);
  store.cancelJob(id, 8);
  assert.equal(store.activeJobs.value[0].status, "cancelled");
  assert.equal(store.activeJobs.value[0].completed, 8);
  assert.equal(sounds, 0);
  store.finishJob(store.startJob({ title: "normal", total: 20 }));
  assert.equal(sounds, 1);
  assert.equal(store.activeJobs.value[1].completed, 20);
});

test("cast additions fill unused keys and duplicate edits preserve the original assignment", async () => {
  const puts = [];
  const { cast } = editors(async (_, options) => {
    if (options?.method === "PUT") puts.push(JSON.parse(options.body));
    return { items: [] };
  });
  await tick();
  cast.addCharacter();
  cast.addCharacter();
  cast.removeCharacter(cast.audiobookCharacters.value[1].uiId);
  cast.addCharacter();
  assert.deepEqual(Array.from(cast.audiobookCharacters.value, c => c.speakerKey), ["narrator", "character-2", "character-1"]);
  const target = Object.assign(new HTMLInputElement(), { value: "Character-2" });
  cast.persistCharacterKey(cast.audiobookCharacters.value[2].uiId, { target });
  assert.equal(target.value, "character-1");
  assert.equal(puts.length, 4);
  assert.ok(cast.audiobookMessage.value.startsWith(i18n.t("productionCharacterCast.keyAlreadyInUse", "")));
});

test("preview and planning wait for the latest blur, and failed rules block synthesis", async () => {
  const puts = [];
  let previews = 0;
  const { rules, ruleModule, unmount } = editors(async (url, options) => {
    if (url.endsWith("/preview")) {
      previews++;
      return { tts_text: "latest" };
    }
    if (options?.method !== "PUT") return { items: [] };
    const pending = Promise.withResolvers();
    puts.push({ ...pending, ...JSON.parse(options.body) });
    return pending.promise;
  });
  await tick();
  rules.addTtsRule("project", "literal");
  const { segments, plans, requests } = viewer({
    plan: selection, lines: [{ type: "complete", result: { selected_count: 1, synthesized_count: 1 } }], ruleModule,
  });
  rules.ttsRules.value[0].pattern = "one";
  const first = rules.persistTtsRulePattern();
  rules.ttsRules.value[0].pattern = "two";
  const second = rules.persistTtsRulePattern();
  const preview = rules.previewTtsRules();
  const range = segments.generateTtsRange({});
  assert.equal(puts.length, 1);
  puts[0].resolve({ items: puts[0].items });
  await first;
  assert.equal(rules.ttsRules.value[0].pattern, "two");
  assert.equal(puts[1].items[0].pattern, "two");
  assert.equal(previews + plans.length, 0);
  puts[1].resolve({ items: puts[1].items });
  await Promise.all([second, preview, range]);
  assert.equal(previews, 1);
  assert.equal(requests.length, 1);
  rules.ttsRules.value[0].pattern = "three";
  const failure = rules.persistTtsRulePattern();
  await tick();
  puts[2].reject(Error("책 읽기 규칙 1행 오류"));
  await failure;
  assert.match(rules.ttsRulesMessage.value, /책 읽기 규칙 1행 오류/);
  assert.equal(await rules.previewTtsRules(), null);
  await segments.generateTtsRange({});
  await segments.generateSelectedTtsSegment({ segmentNo: 2, segmentUid: "second" });
  assert.equal(previews, 1);
  assert.equal(plans.length, 1);
  assert.equal(requests.length, 1);
  const save = rules.persistTtsRulePattern();
  unmount();
  const next = segments.generateTtsRange({});
  await tick();
  assert.equal(plans.length, 1);
  assert.equal(puts[3].items[0].pattern, "three");
  puts[3].resolve({ items: puts[3].items });
  await Promise.all([save, next]);
  assert.equal(plans.length, 2);
});
