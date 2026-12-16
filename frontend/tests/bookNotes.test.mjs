import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { compileScript, compileTemplate, parse } from "@vue/compiler-sfc";
import ts from "typescript";
import * as vue from "vue";
import { renderToString } from "vue/server-renderer";

const url = new URL("../src/renderer/components/library/LibraryBookNotes.vue", import.meta.url);
const { descriptor } = parse(readFileSync(url, "utf8"));
const script = compileScript(descriptor, { id: "notes" });
const template = compileTemplate({ id: "notes", filename: url.pathname, source: descriptor.template.content,
  compilerOptions: { bindingMetadata: script.bindings } });
const compile = code => ts.transpileModule(code, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;

async function fixture(editable, fetchJson) {
  const props = { bookId: editable ? "book" : "package:book", editable };
  let load;
  const exports = {};
  const require = name => name.endsWith("/i18n") ? i18n : name === "vue" ? { ...vue, onMounted: fn => { load = fn; } } : { fetchJson };
  vm.runInNewContext(compile(script.content), { exports, require, Error });
  vm.runInNewContext(compile(template.code), { exports, require });
  const state = exports.default.setup(props, { expose() {} });
  await load();
  const view = { ...exports.default, setup: () => state, render: exports.render };
  return { state, html: () => renderToString(vue.h(view, props)) };
}

test("an imported note renders only the supported markup and never exposes an editor", async () => {
  const { html } = await fixture(false, async path => {
    assert.equal(path, "/books/package%3Abook/notes");
    return { text: "# 책\r\n## 인물\n- **민**과 **친구**\n\n### **열림\n<script>alert(1)</script> [링크](url)" };
  });
  const output = await html();
  assert.match(output, /<h5.*책.*<h6.*인물/);
  assert.match(output, /• .*<strong>민<\/strong>.*<strong>친구<\/strong>/);
  assert.match(output, /mt-3.*### \*\*열림/);
  assert.match(output, /&lt;script&gt;.*\[링크\]\(url\)/);
  assert.doesNotMatch(output, /<script|<button|<textarea/);
});

test("failed save keeps the draft visible until Studio saves it successfully", async () => {
  let locked = true;
  const { state, html } = await fixture(true, async (path, init) => {
    assert.equal(path, "/books/book/notes");
    if (!init) return { text: "" };
    assert.equal(init.method, "PUT");
    if (locked) throw new Error("locked");
    return JSON.parse(init.body);
  });
  assert.ok((await html()).includes(i18n.t("libraryBookNotes.noNotes")));
  state.draft.value = "**입력**";
  await state.save();
  assert.match(await html(), /role="alert".*locked.*<textarea.*\*\*입력\*\*/);
  locked = false;
  await state.save();
  assert.match(await html(), /<strong>입력<\/strong>/);
  assert.doesNotMatch(await html(), /locked|<textarea/);
});

test("load failure blocks editing and long notes retain the last line", async () => {
  const failed = await fixture(true, async () => { throw new Error("failed"); });
  assert.doesNotMatch(await failed.html(), /<button|<textarea/);
  const long = await fixture(true, async () => ({ text: "- **인물**\n".repeat(5000) + "끝" }));
  assert.equal(long.state.lines.value.length, 5001);
  assert.equal(long.state.lines.value.at(-1).parts[0], "끝");
});
