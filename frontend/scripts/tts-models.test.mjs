import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

function loadTs(relativePath) {
  const url = new URL(relativePath, import.meta.url);
  const source = ts.transpileModule(readFileSync(url, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
  }).outputText;
  const exports = {};
  vm.runInNewContext(source, { exports, require: key => key.endsWith("/i18n") ? i18n : createRequire(url)(key), URLSearchParams });
  return exports;
}

const { selectTtsModel, ttsModels } = loadTs("../src/renderer/lib/ttsModels.ts");
const requests = loadTs("../src/renderer/lib/ttsRequest.ts");
const defaults = JSON.parse(readFileSync(new URL("../../shared/tts_defaults.json", import.meta.url), "utf8"));
const secondCheckpoint = "test/second-model";
ttsModels.push({ ...ttsModels[0], checkpoint: secondCheckpoint, defaultSteps: 24 });

test("switching models preserves RF steps and controls, including after reload", () => {
  assert.equal(defaults.checkpoint, "Aratako/Irodori-TTS-v5-Small-MF");
  assert.equal(defaults.numSteps, 4);
  const initial = { ...defaults, cfgScaleSpeaker: 7, modelSteps: {} };
  const original = selectTtsModel(initial, "Aratako/Irodori-TTS-v5-Small");
  assert.equal(selectTtsModel(original, defaults.checkpoint).numSteps, 4);
  let selected = selectTtsModel(original, secondCheckpoint);
  assert.equal(selected.numSteps, 24);
  selected.numSteps = 8;
  selected = JSON.parse(JSON.stringify(selectTtsModel(selected, original.checkpoint)));
  assert.equal(selected.numSteps, 40);
  assert.equal(selected.cfgScaleSpeaker, 7);
  assert.equal(selectTtsModel(selected, secondCheckpoint).numSteps, 8);
  assert.equal(original.numSteps, 40);
  assert.throws(() => selectTtsModel(original, "unknown"), { message: i18n.t("ttsModels.unknownTTSModel", "unknown") });
});

test("sample, project, plan and status requests carry the selected model", () => {
  const settings = selectTtsModel({ ...defaults, modelSteps: {} }, secondCheckpoint);
  for (const build of [requests.buildTtsSynthesisRequestSettings, requests.buildTtsProjectGenerationRequestSettings, requests.buildTtsGenerationPlanSettings]) {
    const request = build(settings, { seedBase: 0 });
    assert.equal(request.checkpoint, secondCheckpoint);
    assert.equal(request.num_steps, 24);
    assert.equal(request.seed_base, 0);
  }
  const query = new URLSearchParams(requests.buildTtsGenerationStatusQuery(settings));
  assert.equal(query.get("checkpoint"), secondCheckpoint);
  assert.equal(query.get("num_steps"), "24");
});
