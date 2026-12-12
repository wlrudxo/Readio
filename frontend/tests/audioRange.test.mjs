import assert from "node:assert/strict";
import test from "node:test";
import { resolveAudioRange } from "../src/electron/audioRange.ts";

for (const [header, size, expected] of [
  [null, 100, { status: 200, start: 0, end: 99 }],
  [null, 0, { status: 200, start: 0, end: -1 }],
  ["bytes=10-19", 100, { status: 206, start: 10, end: 19 }],
  ["bytes=10-", 100, { status: 206, start: 10, end: 99 }],
  ["bytes=90-999", 100, { status: 206, start: 90, end: 99 }],
  ["bytes=-10", 100, { status: 206, start: 90, end: 99 }],
  ["bytes=-200", 100, { status: 206, start: 0, end: 99 }],
  ["bytes=-99999999999999999999", 100, { status: 206, start: 0, end: 99 }],
  ["bytes=10-99999999999999999999", 100, { status: 206, start: 10, end: 99 }],
  ["bytes=20-10", 100, { status: 416, start: 0, end: -1 }],
  ["bytes=100-", 100, { status: 416, start: 0, end: -1 }],
  ["bytes=-0", 100, { status: 416, start: 0, end: -1 }],
  ["bytes=0-", 0, { status: 416, start: 0, end: -1 }],
  ["bytes=99999999999999999999-", 100, { status: 416, start: 0, end: -1 }],
  ["bytes=-", 100, { status: 200, start: 0, end: 99 }],
  ["bytes=0-1,4-5", 100, { status: 200, start: 0, end: 99 }],
]) {
  test(`${header ?? "no range"}, size=${size}`, () => {
    assert.deepEqual(resolveAudioRange(header, size), expected);
  });
}
