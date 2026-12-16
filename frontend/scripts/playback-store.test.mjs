import * as i18n from "../src/renderer/i18n.ts";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import * as vue from "vue";

const code = ts.transpileModule(readFileSync(new URL("../src/renderer/store/playbackStore.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const timelineCode = ts.transpileModule(readFileSync(new URL("../src/renderer/composables/useTimelineAudioPlayer.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const tick = () => new Promise(resolve => setImmediate(resolve));
const item = (book, no) => ({
  segment_no: no, segment_uid: `${book}-${no}`, text: `Synthetic sentence ${no}`,
  start_ms: (no - 1) * 10000, end_ms: no * 10000, duration_ms: 10000,
  has_segment_audio: true, audio_url: `/fake/${book}/${no}`,
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function fixture(t, { realTimeline = false } = {}) {
  const scope = vue.effectScope();
  t.after(() => scope.stop());
  const calls = { reload: [], seek: [], offset: [], play: [], reads: [], writes: [], media: [] };
  const audios = [];
  class FakeAudio {
    src = "";
    currentTime = 0;
    duration = 20;
    readyState = 1;
    paused = true;
    seeking = false;
    listeners = new Map();
    constructor() { audios.push(this); }
    addEventListener(event, callback) { this.listeners.set(event, callback); }
    removeEventListener(event) { this.listeners.delete(event); }
    emit(event) { this.listeners.get(event)?.(); }
    load() { this.currentTime = 0; }
    removeAttribute() { this.src = ""; }
    pause() { this.paused = true; this.emit("pause"); }
    async play() { calls.play.push(this.src); this.paused = false; this.emit("playing"); }
  }
  const choice = deferred();
  let options;
  const pending = (kind, value) => {
    const call = { ...deferred(), book: options.bookId.value, value };
    calls[kind].push(call);
    return call.promise;
  };
  let player = {
    activeMedia: vue.ref(null), mediaItems: vue.ref([]), currentItemSegmentNo: vue.ref(null),
    currentTimeSec: vue.ref(0), durationSec: vue.ref(20), isPlaying: vue.ref(false),
    isLoading: vue.ref(false), loadingMediaItems: vue.ref(false), audioLoadError: vue.ref(""),
    mediaItemsError: vue.ref(""), playbackRate: vue.ref(1), volume: vue.ref(1), playbackMode: vue.ref("continue"),
    canPlaySegment: () => true,
    reloadMediaItems: () => pending("reload"),
    seekToSegment: no => pending("seek", no),
    seekToOffset: offset => pending("offset", offset),
    seekBySeconds: delta => pending("offset", delta),
    seekByRatio: ratio => pending("offset", ratio),
    play: async () => { calls.play.push(options.bookId.value); player.isPlaying.value = true; },
    pause: () => { player.isPlaying.value = false; },
  };
  const modules = {
    vue,
    pinia: { defineStore: (_name, setup) => setup },
    "./appSettingsStore": { useAppSettingsStore: () => ({ appSettings: { tts: {} } }) },
    "../lib/api": { getAppConfig: async () => ({}), patchAppConfig: async () => {} },
    "../lib/listeningState": {
      choosePosition: () => choice.promise, getListeningRecord: () => null, loadListeningState: async () => {},
      saveListeningRecord: async () => {}, sharedBookId: id => id, syncListeningState: async () => {},
    },
    "../lib/playbackPositionStorage": {
      getStoredPlaybackPosition: book => {
        const call = { ...deferred(), book };
        calls.reads.push(call);
        return call.promise;
      },
      writeStoredPlaybackPosition: async (book, position) => calls.writes.push({ book, position }),
    },
    "../lib/compactPlaybackBridge": { initializeCompactPlaybackBridge() {}, publishCompactPlaybackSnapshot() {} },
    "../lib/readerLocation": { normalizeViewerSegmentNo: value => Number.isInteger(value) && value > 0 ? value : null },
    "../composables/useTimelineAudioPlayer": { useTimelineAudioPlayer: value => { options = value; return player; } },
  };
  const window = {
    addEventListener() {}, setTimeout: () => 1, setInterval: () => 1, clearInterval() {},
    requestAnimationFrame: () => 1, cancelAnimationFrame() {},
  };
  if (realTimeline) {
    const timelineExports = {};
    vm.runInNewContext(timelineCode, {
      exports: timelineExports, console, Audio: FakeAudio, URL, window,
      require: name => {
        if (name.endsWith("/i18n")) return i18n;
        if (name === "vue") return { ...vue, onBeforeUnmount: vue.onScopeDispose };
        if (name === "../lib/api") return {
          apiUrl: url => url,
          getAudioPlayback: book => {
            const call = { ...deferred(), book };
            calls.media.push(call);
            return call.promise;
          },
        };
        assert.equal(name, "../lib/readerLocation");
        return modules[name];
      },
    });
    modules["../composables/useTimelineAudioPlayer"] = {
      useTimelineAudioPlayer: value => {
        options = value;
        player = timelineExports.useTimelineAudioPlayer(value);
        return player;
      },
    };
  }
  const exports = {};
  vm.runInNewContext(code, {
    exports, console,
    window,
    document: { addEventListener() {} },
    require: name => {
      if (name.endsWith("/i18n")) return i18n;
      assert.ok(name in modules, `Unexpected dependency: ${name}`);
      return modules[name];
    },
  });
  const store = scope.run(() => exports.usePlaybackStore());
  function open(book, { media = true } = {}) {
    store.setContext(book, 0);
    const items = [item(book, 1), item(book, 2)];
    store.setExternalItems(items);
    if (!realTimeline) {
      player.activeMedia.value = media ? { items, chapter_uid: `${book}-chapter` } : null;
      player.currentItemSegmentNo.value = null;
      player.isPlaying.value = false;
    }
  }
  return { store, player, calls, open, choice, audios };
}

function manifest(book) {
  return { media: [{
    media_uid: `${book}-media`, chapter_uid: `${book}-chapter`, revision: "1",
    audio_url: `https://synthetic.invalid/${book}.wav`, duration_ms: 20000,
    chapter_start_ms: 0, lead_in_ms: 0, items: [item(book, 1), item(book, 2)],
  }] };
}

for (const keep of ["cloud", "current", "later seek", "missing audio"]) {
  test(`real timeline: playback moved while choosing a position (${keep})`, async t => {
    const { store, calls, open, choice, audios } = fixture(t, { realTimeline: true });
    open("A");
    await tick();
    calls.media[0].resolve(manifest("A"));
    calls.reads.at(-1).resolve({ segment_uid: "A-1", offset_ms: 3000 });
    await tick();
    await store.handlePlayToggle();
    store.selectNext();
    await tick();
    assert.equal(store.currentSegmentNo.value, 2);
    if (keep === "missing audio") store.setExternalItems([item("A", 1), item("A", 2), item("A", 3)]);
    const uid = keep === "missing audio" ? "A-3" : "A-1";
    const conflict = { book_id: "A", kind: "playback", value: { segment_uid: uid, offset_ms: 4000 } };
    const resolving = store.resolvePositionConflict(conflict, keep === "current" ? "current" : "cloud");
    await tick();
    assert.equal(calls.writes.at(-1).position.segment_uid, "A-2");
    const count = calls.reads.length;
    if (keep === "later seek") store.seekBySeconds(1);
    if (keep === "cloud") audios[0].readyState = 0;
    choice.resolve();
    await tick();
    if (keep === "cloud" || keep === "missing audio") {
      assert.equal(calls.reads.length, count + 1);
      calls.reads.at(-1).resolve(conflict.value);
    }
    if (keep === "cloud") {
      await tick();
      assert.equal(store.effectiveIsPlaying.value, false);
      audios[0].readyState = 1;
      audios[0].emit("loadedmetadata");
    }
    await resolving;
    await tick();
    if (keep === "missing audio") {
      assert.equal(store.playbackRestoreError.value, i18n.t("playback.savedSentenceHasNoAudioHistory"));
      assert.equal(store.effectiveIsPlaying.value, false);
      return;
    }
    assert.equal(store.currentSegmentNo.value, keep === "cloud" ? 1 : 2);
    assert.equal(audios[0].currentTime, keep === "cloud" ? 4 : keep === "current" ? 10 : 11);
    assert.equal(store.effectiveIsPlaying.value, keep !== "later seek");
  });
}

test("real timeline: a stale manifest completion must not start the new book", async t => {
  const { store, calls, open, audios } = fixture(t, { realTimeline: true });
  open("A");
  await tick();
  calls.media[0].resolve(manifest("A"));
  await tick();
  const request = store.playSegmentFromStart(1);
  open("B");
  await tick();
  calls.media[2].resolve(manifest("B"));
  await tick();
  calls.media[1].resolve(manifest("A"));
  await request;
  assert.equal(calls.play.length, 0);
  assert.equal(audios[0].src, "");
  assert.equal(store.selectedSegmentNo.value, null);
});

test("real timeline: a new sentence selected during metadata loading keeps its position", async t => {
  const { store, calls, open, audios } = fixture(t, { realTimeline: true });
  open("A");
  await tick();
  calls.media[0].resolve(manifest("A"));
  await tick();
  audios[0].readyState = 0;
  const first = store.playSegmentFromStart(1);
  calls.media[1].resolve(manifest("A"));
  await tick();
  const second = store.playSegmentFromStart(2);
  calls.media[2].resolve(manifest("A"));
  await tick();
  audios[0].readyState = 1;
  audios[0].emit("loadedmetadata");
  await Promise.all([first, second]);
  assert.equal(store.currentSegmentNo.value, 2);
  assert.equal(audios[0].currentTime, 10);
  assert.equal(calls.play.length, 1);
});

for (const seek of ["seconds", "ratio"]) {
  test(`real timeline: a ${seek} seek during metadata loading keeps the user's offset`, async t => {
    const { store, calls, open, audios } = fixture(t, { realTimeline: true });
    open("A");
    await tick();
    calls.media[0].resolve(manifest("A"));
    await tick();
    audios[0].readyState = 0;
    const first = store.playSegmentFromStart(1);
    calls.media[1].resolve(manifest("A"));
    await tick();
    if (seek === "seconds") store.seekBySeconds(3);
    else store.seekByRatio(0.5);
    await tick();
    audios[0].readyState = 1;
    audios[0].emit("loadedmetadata");
    await first;
    await tick();
    assert.equal(audios[0].currentTime, seek === "seconds" ? 3 : 5);
    assert.equal(calls.play.length, 0);
  });
}

test("latest play request reloads, seeks, then plays; reload/seek failures propagate and allow retry", async t => {
  const { store, calls, open } = fixture(t);
  open("A");
  for (const failureAt of ["reload", "seek", null]) {
    const request = store.playSegmentFromStart(1);
    const rejected = failureAt ? assert.rejects(request, /synthetic failure/) : null;
    if (failureAt === "reload") calls.reload.at(-1).reject(new Error("synthetic failure"));
    else {
      calls.reload.at(-1).resolve();
      await tick();
      if (failureAt === "seek") calls.seek.at(-1).reject(new Error("synthetic failure"));
      else calls.seek.at(-1).resolve();
    }
    await (rejected ?? request);
    assert.equal(calls.play.length, failureAt ? 0 : 1);
  }
  assert.equal(calls.seek.length, 2);
});

for (const boundary of ["reload", "seek"]) {
  for (const returnToA of [false, true]) {
    test(`book switch${returnToA ? " A-B-A" : " A-B"} during ${boundary} cannot seek/play the new context`, async t => {
      const { store, calls, open } = fixture(t);
      open("A");
      const request = store.playSegmentFromStart(1);
      if (boundary === "seek") { calls.reload[0].resolve(); await tick(); }
      open("B");
      if (returnToA) open("A");
      calls[boundary][0].resolve();
      await tick();
      // Drain any erroneous continuation so a failure never leaves a running task.
      for (const call of calls.seek) call.resolve();
      await request;
      assert.equal(calls.seek.length, boundary === "seek" ? 1 : 0);
      assert.equal(calls.play.length, 0);
    });
  }

  test(`new same-book play supersedes an older request waiting for ${boundary}`, async t => {
    const { store, calls, open, player } = fixture(t);
    open("A");
    const first = store.playSegmentFromStart(1);
    if (boundary === "seek") { calls.reload[0].resolve(); await tick(); }
    const second = store.playSegmentFromStart(2);
    calls.reload[1].resolve();
    await tick();
    calls.seek.at(-1).resolve();
    await second;
    player.isPlaying.value = false;
    calls[boundary][0].resolve();
    await tick();
    for (const call of calls.seek) call.resolve();
    await first;
    assert.equal(calls.seek.length, boundary === "seek" ? 2 : 1);
    assert.equal(calls.play.length, 1);
    assert.equal(store.selectedSegmentNo.value, 2);
  });
}

for (const intent of ["next", "pause", "seek-seconds", "seek-ratio"]) {
  test(`${intent} while a start seek is pending prevents its late autoplay`, async t => {
    const { store, calls, open, player } = fixture(t);
    open("A");
    const first = store.playSegmentFromStart(1);
    calls.reload[0].resolve();
    await tick();
    if (intent === "next") store.selectNext();
    if (intent === "pause") { player.isPlaying.value = true; await store.handlePlayToggle(); }
    if (intent === "seek-seconds") store.seekBySeconds(3);
    if (intent === "seek-ratio") store.seekByRatio(0.5);
    calls.seek[0].resolve();
    await first;
    assert.equal(calls.play.length, 0);
  });
}

test("a delayed position read from a previous A visit cannot select in the new A visit", async t => {
  const { store, calls, open } = fixture(t);
  open("A");
  const oldReads = [...calls.reads];
  open("B");
  open("A");
  for (const read of oldReads) read.resolve({ segment_uid: "A-1", offset_ms: 3000 });
  await tick();
  assert.equal(store.selectedSegmentNo.value, null);
  assert.equal(calls.offset.length, 0);
});

test("same-book context refresh does not cancel the current play request", async t => {
  const { store, calls, open } = fixture(t);
  open("A");
  const request = store.playSegmentFromStart(1);
  store.setContext("A", 1, "Updated title");
  calls.reload[0].resolve();
  await tick();
  calls.seek[0].resolve();
  await request;
  assert.equal(calls.play.length, 1);
});

test("an unresolved saved UID remains protected through seek and pause until explicit sentence playback", async t => {
  const { store, calls, player, open } = fixture(t);
  open("A");
  calls.reads.at(-1).resolve({ segment_uid: "removed-uid", offset_ms: 3000 });
  await tick();
  const error = store.playbackRestoreError.value;
  assert.ok(error);
  store.selectedSegmentNo.value = 1;
  store.seekBySeconds(3);
  store.seekByRatio(0.5);
  player.isPlaying.value = true;
  await tick();
  await store.handlePlayToggle();
  await tick();
  assert.equal(store.playbackRestoreError.value, error);
  assert.equal(calls.writes.length, 0);
  const request = store.playSegmentFromStart(2);
  calls.reload[0].resolve();
  await tick();
  calls.seek[0].resolve();
  await request;
  await tick();
  await store.handlePlayToggle();
  await tick();
  assert.equal(store.playbackRestoreError.value, "");
  assert.equal(calls.writes.at(-1).position.segment_uid, "A-2");
});

test("real timeline: a fresh store restores the saved UID and offset after segment renumbering", async t => {
  const first = fixture(t, { realTimeline: true });
  first.open("A");
  await tick();
  first.calls.media[0].resolve(manifest("A"));
  first.calls.reads.at(-1).resolve({ segment_uid: "A-1", offset_ms: 3000 });
  await tick();
  assert.equal(first.audios[0].currentTime, 3);
  assert.equal(first.calls.writes.length, 0);
  await first.store.handlePlayToggle();
  first.store.seekBySeconds(1);
  await tick();
  await first.store.handlePlayToggle();
  await tick();
  const saved = first.calls.writes.at(-1).position;
  assert.equal(saved.segment_uid, "A-1");
  assert.equal(saved.offset_ms, 4000);

  const second = fixture(t, { realTimeline: true });
  second.open("A");
  const renumbered = manifest("A");
  for (const segment of renumbered.media[0].items) segment.segment_no += 8;
  second.store.setExternalItems(renumbered.media[0].items);
  await tick();
  second.calls.media[0].resolve(renumbered);
  second.calls.reads.at(-1).resolve(saved);
  await tick();
  assert.equal(second.store.currentSegmentNo.value, 9);
  assert.equal(second.audios[0].currentTime, 4);
  assert.equal(second.calls.play.length, 0);
  assert.equal(second.calls.writes.length, 0);
});

for (const nextBook of ["B", "A"]) {
  test(`old restore completion preserves the pending restore for a new ${nextBook} visit`, async t => {
    const { calls, open, player, store } = fixture(t);
    open("A");
    calls.reads.at(-1).resolve({ segment_uid: "A-1", offset_ms: 3000 });
    await tick();
    assert.ok(calls.offset.length > 0);
    const oldSeeks = [...calls.offset];
    open("B", { media: false });
    if (nextBook === "A") open("A", { media: false });
    calls.reads.at(-1).resolve({ segment_uid: `${nextBook}-2`, offset_ms: 4000 });
    await tick();
    for (const seek of oldSeeks) seek.resolve();
    await tick();
    player.activeMedia.value = { items: [item(nextBook, 1), item(nextBook, 2)] };
    await tick();
    const latest = calls.offset.slice(oldSeeks.length);
    assert.ok(latest.length > 0, "new pending restore must survive the old completion");
    assert.ok(latest.every(call => call.book === nextBook && call.value === 14));
    for (const seek of latest) seek.resolve();
    await tick();
    store.seekBySeconds(1);
    player.isPlaying.value = true;
    await tick();
    player.isPlaying.value = false;
    await tick();
    assert.equal(calls.writes.at(-1).position.segment_uid, `${nextBook}-2`);
  });
}
