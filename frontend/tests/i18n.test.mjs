import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

function keys(locale) {
  const url = new URL(`../src/renderer/locales/${locale}.json`, import.meta.url);
  return Object.keys(JSON.parse(readFileSync(url, "utf8"))).sort();
}

test("Studio locales share the same message keys", () => {
  for (const locale of ["ko", "ja", "zh-CN"]) assert.deepEqual(keys(locale), keys("en"), locale);
});
