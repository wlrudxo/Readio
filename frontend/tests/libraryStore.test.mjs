import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import { createPinia } from "pinia";

const { outputFiles } = await build({
  entryPoints: [fileURLToPath(new URL("../src/renderer/store/libraryStore.ts", import.meta.url))],
  bundle: true, platform: "node", format: "cjs", external: ["vue", "pinia"], write: false,
});
const bundle = {};
new Function("module", "require", outputFiles[0].text)(bundle, createRequire(import.meta.url));

function library(t, fetch) {
  t.mock.method(globalThis, "fetch", async (url, options) =>
    url.endsWith("/library/folders") ? Response.json({ sections: {} }) : fetch(url, options));
  return bundle.exports.useLibraryStore(createPinia());
}

test("startup retries refused connections but reports the first HTTP artifact error with its path", async t => {
  let calls = 0;
  const store = library(t, () => {
    if (++calls === 1) throw new TypeError("Failed to fetch");
    return Response.json({ detail: { message: "Malformed book.json at /test/book.json" } }, { status: 409 });
  });
  await store.loadBooks("project");
  assert.equal(calls, 2);
  assert.match(store.errorMessage, /\/test\/book.json/);
});

test("visible progress comes first and a stale batch cannot update the new shelf", async t => {
  const pending = Promise.withResolvers();
  const batches = [];
  const store = library(t, (url, options) => {
    if (url.endsWith("studio-progress")) {
      batches.push(JSON.parse(options.body));
      return pending.promise;
    }
    if (url.endsWith("section=project")) return Response.json({ items: [{ id: "a" }, { id: "b" }], remaining: ["c"] });
    if (url.endsWith("catalog/project")) return Response.json({ items: [{ id: "c" }] });
    return Response.json({ items: [{ id: "package:b" }], remaining: [] });
  });
  await store.loadBooks("project", () => ["b"]);
  assert.equal(store.books.length, 3);
  assert.equal(store.progressPending, 3);
  assert.deepEqual(batches, [["b"]]);
  await store.loadBooks("package");
  pending.resolve(Response.json({ b: { studio_progress: { generated_count: 1 } } }));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(store.progressPending, 0);
  assert.deepEqual(store.books, [{ id: "package:b" }]);
  assert.equal(batches.length, 1);
});
