import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import * as vue from "vue";

const tick = () => new Promise(resolve => setImmediate(resolve));
const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
const compile = source => ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
}).outputText;
const config = settings => ({
  schema_version: 2, app_settings: settings, viewer_settings: { theme: "paper" },
  production_defaults: { includeUnprocessed: true }, player: { volume: 1 },
});

// Keep the real API queue: a fake patchAppConfig would invent parallel writes
// that the production API never permits. Only HTTP and the debounce clock vary.
function fixture(t) {
  const calls = [];
  const timers = new Map();
  let now = 0;
  let timerId = 0;
  let saved;
  const api = {};
  vm.runInNewContext(compile(read("../src/renderer/lib/api.ts")), {
    require: () => i18n,
    exports: api, Error, TypeError, setTimeout,
    fetch: (url, options) => new Promise((resolve, reject) => {
      const body = options?.body ? JSON.parse(options.body) : undefined;
      calls.push({ url, method: options?.method ?? "GET", body, reject,
        succeed(value = body) {
          if (body) saved = structuredClone(body);
          resolve({ ok: true, json: async () => value });
        },
        fail(message) { resolve({ ok: false, status: 500, json: async () => ({ detail: message }) }); },
      });
    }),
  });
  const models = {};
  const catalog = JSON.parse(read("../../shared/tts_models.json"));
  vm.runInNewContext(compile(read("../src/renderer/lib/ttsModels.ts")), {
    exports: models, Error, require: key => key.endsWith("/i18n") ? i18n : catalog,
  });
  const exports = {};
  vm.runInNewContext(compile(read("../src/renderer/store/appSettingsStore.ts")), {
    exports, Error, console: { error() {} },
    window: {
      setTimeout(callback, delay) { const id = ++timerId; timers.set(id, { at: now + delay, callback }); return id; },
      clearTimeout(id) { timers.delete(id); },
    },
    require: name => {
      if (name.endsWith("/i18n")) return i18n;
      if (name === "vue") return vue;
      if (name === "pinia") return { defineStore: (_id, setup) => setup };
      if (name === "../lib/api") return api;
      if (name === "../lib/ttsModels") return models;
      assert.equal(name, "../../../../shared/tts_defaults.json");
      return JSON.parse(read("../../shared/tts_defaults.json"));
    },
  });
  const scope = vue.effectScope();
  t.after(() => scope.stop());
  const store = scope.run(() => exports.useAppSettingsStore());
  return { store, api, calls, get saved() { return saved; },
    async advance(ms) {
      await vue.nextTick();
      now += ms;
      for (const [id, timer] of timers) {
        if (timer.at <= now) { timers.delete(id); timer.callback(); }
      }
      await tick();
    },
    async hydrate(settings = {}) {
      const loading = store.loadAppSettings();
      await tick();
      calls.at(-1).succeed(config(settings));
      await loading;
    },
  };
}

test("hydration normalizes settings without writing defaults back", async t => {
  const f = fixture(t);
  assert.equal(f.store.appSettingsHydrated.value, false);
  await f.hydrate({ hideVisualAssets: true, completionSoundId: "invalid", tts: { numSteps: 999 } });
  await f.advance(150);
  assert.equal(f.calls.length, 1);
  assert.equal(f.store.appSettingsHydrated.value, true);
  assert.equal(f.store.appSettings.value.hideVisualAssets, true);
  assert.equal(f.store.appSettings.value.completionSoundId, "windows-notify-system-generic");
  assert.equal(f.store.appSettings.value.tts.numSteps, 100);
});

test("150ms debounce saves only the last user settings and retains other config sections", async t => {
  const f = fixture(t);
  await f.hydrate();
  f.store.updateAppSettings({ ttsSampleVoice: "first" });
  await f.advance(149);
  assert.equal(f.calls.length, 1);
  f.store.updateAppSettings({ ttsSampleVoice: "latest" });
  await f.advance(149);
  assert.equal(f.calls.length, 1);
  await f.advance(1);
  assert.equal(f.calls[1].method, "PUT");
  assert.equal(f.calls[1].body.app_settings.ttsSampleVoice, "latest");
  assert.equal(f.calls[1].body.viewer_settings.theme, "paper");
  assert.equal(f.calls[1].body.player.volume, 1);
  f.calls[1].succeed();
  await tick();
  assert.equal(f.saved.app_settings.ttsSampleVoice, "latest");
});

for (const firstFails of [false, true]) {
  test(`a delayed ${firstFails ? "failed" : "successful"} save settles before a newer save starts`, async t => {
    const f = fixture(t);
    await f.hydrate();
    f.store.updateAppSettings({ ttsSampleVoice: "old" });
    await f.advance(150);
    f.store.updateAppSettings({ ttsSampleVoice: "latest" });
    f.store.updateTtsSettings({ sameSpeakerPauseMs: 321 });
    await f.advance(150);
    assert.equal(f.calls.length, 2, "new PUT cannot complete ahead of the old PUT: it has not started");
    assert.equal(f.store.appSettings.value.ttsSampleVoice, "latest");
    if (firstFails) f.calls[1].fail("old save failed");
    else f.calls[1].succeed();
    await tick();
    assert.equal(f.calls.length, 3);
    assert.equal(f.calls[2].body.app_settings.ttsSampleVoice, "latest");
    assert.equal(f.calls[2].body.app_settings.tts.sameSpeakerPauseMs, 321);
    assert.equal(f.store.appSettingsPersistError.value, firstFails ? "old save failed" : "");
    f.calls[2].succeed();
    await tick();
    assert.equal(f.saved.app_settings.ttsSampleVoice, "latest");
    assert.equal(f.store.appSettings.value.ttsSampleVoice, "latest");
    assert.equal(f.store.appSettingsPersistError.value, "");
    // A subsequent session reads exactly the last successful server snapshot.
    const restarted = fixture(t);
    await restarted.hydrate(f.saved.app_settings);
    assert.equal(restarted.store.appSettings.value.ttsSampleVoice, "latest");
    assert.equal(restarted.store.appSettings.value.tts.sameSpeakerPauseMs, 321);
  });
}

test("latest save failure preserves user settings and the error until an explicit edit succeeds", async t => {
  const f = fixture(t);
  await f.hydrate();
  f.store.updateAppSettings({ ttsSampleVoice: "old" });
  await f.advance(150);
  f.store.updateAppSettings({ ttsSampleVoice: "latest" });
  await f.advance(150);
  f.calls[1].succeed();
  await tick();
  f.calls[2].reject(new TypeError("latest network failure"));
  await tick();
  assert.equal(f.store.appSettingsPersistError.value, "latest network failure");
  assert.equal(f.store.appSettings.value.ttsSampleVoice, "latest");
  assert.equal(f.saved.app_settings.ttsSampleVoice, "old");
  await f.advance(10000);
  assert.equal(f.calls.length, 3, "no automatic retry");
  assert.equal(f.store.appSettingsPersistError.value, "latest network failure");
  f.store.updateAppSettings({ completionSoundEnabled: true });
  await f.advance(150);
  assert.equal(f.calls[3].body.app_settings.ttsSampleVoice, "latest");
  assert.equal(f.store.appSettingsPersistError.value, "latest network failure");
  f.calls[3].succeed();
  await tick();
  assert.equal(f.saved.app_settings.ttsSampleVoice, "latest");
  assert.equal(f.store.appSettingsPersistError.value, "");
});

test("failed initial hydration exposes an error and retains the existing post-failure edit contract", async t => {
  const f = fixture(t);
  const loading = f.store.loadAppSettings();
  await tick();
  f.calls[0].fail("load failed");
  await loading;
  assert.equal(f.store.appSettingsHydrated.value, true);
  assert.equal(f.store.appSettingsLoadError.value, "load failed");
  await f.advance(150);
  assert.equal(f.calls.length, 1);
  f.store.updateAppSettings({ hideVisualAssets: true });
  await f.advance(150);
  assert.equal(f.calls[1].method, "GET", "uncached save loads the remaining config first");
  f.calls[1].succeed(config({}));
  await tick();
  assert.equal(f.calls[2].body.app_settings.hideVisualAssets, true);
  f.calls[2].succeed();
  await tick();
  assert.equal(f.store.appSettingsLoadError.value, "load failed");
  assert.equal(f.store.appSettingsPersistError.value, "");
});

test("a stale config GET cannot undo a completed save or contaminate the next section patch", async t => {
  const f = fixture(t);
  await f.hydrate({ ttsSampleVoice: "old" });
  const reading = f.api.getAppConfig();
  await tick();
  const staleRead = f.calls.at(-1);
  const saving = f.api.patchAppConfig({ app_settings: { ttsSampleVoice: "latest" } });
  await tick();
  f.calls.at(-1).succeed();
  await saving;
  staleRead.succeed(config({ ttsSampleVoice: "old" }));
  const readResult = await reading;
  const nextSave = f.api.patchAppConfig({ viewer_settings: { theme: "dark" } });
  await tick();
  const nextRequest = f.calls.at(-1);
  nextRequest.succeed();
  await nextSave;
  assert.equal(readResult.app_settings.ttsSampleVoice, "latest");
  assert.equal(nextRequest.body.app_settings.ttsSampleVoice, "latest");
  assert.equal(nextRequest.body.viewer_settings.theme, "dark");
  assert.equal(nextRequest.body.player.volume, 1);
});

test("a failed save does not invalidate an in-flight authoritative config read", async t => {
  const f = fixture(t);
  await f.hydrate({ ttsSampleVoice: "old" });
  const reading = f.api.getAppConfig();
  await tick();
  const pendingRead = f.calls.at(-1);
  const saving = f.api.patchAppConfig({ app_settings: { ttsSampleVoice: "unsaved" } });
  const rejected = assert.rejects(saving, /save failed/);
  await tick();
  f.calls.at(-1).fail("save failed");
  await rejected;
  pendingRead.succeed(config({ ttsSampleVoice: "server" }));
  const readResult = await reading;
  const nextSave = f.api.patchAppConfig({ viewer_settings: { theme: "dark" } });
  await tick();
  const nextRequest = f.calls.at(-1);
  nextRequest.succeed();
  await nextSave;
  assert.equal(readResult.app_settings.ttsSampleVoice, "server");
  assert.equal(nextRequest.body.app_settings.ttsSampleVoice, "server");
});
