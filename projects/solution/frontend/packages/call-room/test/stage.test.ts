import assert from "node:assert/strict";
import { test } from "node:test";

import {
  cameraKey,
  chromeStays,
  clampPage,
  cornerPoint,
  holdSpeaker,
  layoutFor,
  NO_SPEAKER,
  nextCorner,
  pagesOf,
  pageSize,
  shareKey,
  snapCorner,
  type LayoutInput,
} from "../src/stage/model.ts";

const base: LayoutInput = { others: [], shares: [], pin: null, speaker: null, choice: "auto" };
const with_ = (patch: Partial<LayoutInput>): LayoutInput => ({ ...base, ...patch });

test("alone, one other, two others", () => {
  assert.deepEqual(layoutFor(base), { kind: "alone" });
  assert.deepEqual(layoutFor(with_({ others: ["a"] })), { kind: "focus", main: cameraKey("a"), strip: [] });
  assert.deepEqual(layoutFor(with_({ others: ["a", "b"] })), { kind: "focus", main: cameraKey("a"), strip: [cameraKey("b")] });
  assert.deepEqual(layoutFor(with_({ others: ["a", "b"], speaker: "b" })), { kind: "focus", main: cameraKey("b"), strip: [cameraKey("a")] });
});

test("a speaker who left is not followed", () => {
  assert.deepEqual(layoutFor(with_({ others: ["a", "b"], speaker: "gone" })), { kind: "focus", main: cameraKey("a"), strip: [cameraKey("b")] });
});

test("three or more others are a grid; Speaker view follows the speaker", () => {
  const others = ["a", "b", "c"];
  assert.deepEqual(layoutFor(with_({ others })), { kind: "grid", keys: others.map(cameraKey) });
  assert.deepEqual(layoutFor(with_({ others, choice: "speaker", speaker: "c" })), { kind: "focus", main: cameraKey("c"), strip: [cameraKey("a"), cameraKey("b")] });
  assert.deepEqual(layoutFor(with_({ others: ["a", "b"], choice: "grid" })), { kind: "grid", keys: [cameraKey("a"), cameraKey("b")] });
});

test("one other stays focused whatever the choice", () => {
  assert.equal(layoutFor(with_({ others: ["a"], choice: "grid" })).kind, "focus");
});

test("a screen share takes the stage; a pin beats it; a stale pin is ignored", () => {
  const others = ["a", "b", "c"];
  assert.deepEqual(layoutFor(with_({ others, shares: ["b"] })), { kind: "focus", main: shareKey("b"), strip: others.map(cameraKey) });
  assert.deepEqual(layoutFor(with_({ others, shares: ["b"], pin: cameraKey("a") })), { kind: "focus", main: cameraKey("a"), strip: [shareKey("b"), cameraKey("b"), cameraKey("c")] });
  assert.equal(layoutFor(with_({ others, pin: cameraKey("zzz") })).kind, "grid");
});

test("a pin holds the stage even when you are the only one left sharing", () => {
  assert.deepEqual(layoutFor(with_({ others: ["a"], pin: cameraKey("a") })), { kind: "focus", main: cameraKey("a"), strip: [] });
});

test("the speaker changes only after 1.5 s, and the first speaker at once", () => {
  let state = holdSpeaker(NO_SPEAKER, ["a"], 0);
  assert.equal(state.current, "a");
  state = holdSpeaker(state, ["b"], 1000);
  assert.equal(state.current, "a");
  state = holdSpeaker(state, ["b"], 2400);
  assert.equal(state.current, "a", "1.4 s is not enough");
  state = holdSpeaker(state, ["b"], 2500);
  assert.equal(state.current, "b");
});

test("a speaker who stops before the hold does not take the stage; silence keeps the last speaker", () => {
  let state = holdSpeaker(NO_SPEAKER, ["a"], 0);
  state = holdSpeaker(state, ["b"], 1000);
  state = holdSpeaker(state, ["a"], 1500);
  assert.equal(state.candidate, null);
  state = holdSpeaker(state, ["b"], 2000);
  state = holdSpeaker(state, ["b"], 3000);
  assert.equal(state.current, "a", "the clock restarted at 2000");
  state = holdSpeaker(state, [], 9000);
  assert.equal(state.current, "a");
});

test("a share or a pin freezes the speaker, and an unchanged state is the same object", () => {
  const state = holdSpeaker(NO_SPEAKER, ["a"], 0);
  assert.equal(holdSpeaker(state, ["b"], 10_000, true), state);
  assert.equal(holdSpeaker(state, ["a"], 10), state);
});

test("page size by width, paging and clamping", () => {
  assert.equal(pageSize(360), 4);
  assert.equal(pageSize(768), 9);
  assert.equal(pageSize(1440), 16);
  assert.deepEqual(pagesOf([1, 2, 3, 4, 5], 4), [[1, 2, 3, 4], [5]]);
  assert.deepEqual(pagesOf([], 4), []);
  assert.equal(clampPage(5, 2), 1);
  assert.equal(clampPage(-1, 2), 0);
  assert.equal(clampPage(3, 0), 0);
});

test("a dropped thumbnail snaps to the nearest corner and sits flush in it", () => {
  assert.equal(snapCorner(10, 10, 300, 600), "tl");
  assert.equal(snapCorner(290, 20, 300, 600), "tr");
  assert.equal(snapCorner(40, 590, 300, 600), "bl");
  assert.equal(snapCorner(200, 400, 300, 600), "br");
  assert.deepEqual(cornerPoint("br", 300, 600, 96, 128), { x: 204, y: 472 });
  assert.deepEqual(cornerPoint("tl", 300, 600, 96, 128), { x: 0, y: 0 });
  assert.deepEqual(cornerPoint("tr", 50, 50, 96, 128), { x: 0, y: 0 }, "a box smaller than the thumbnail does not go negative");
  assert.equal(nextCorner("tr"), "br");
  assert.equal(nextCorner("tl"), "tr");
});

test("chrome stays for any one reason, and goes with none", () => {
  const none = { alone: false, reconnecting: false, sheetOpen: false, banner: false, pending: false };
  assert.equal(chromeStays(none), false);
  for (const reason of Object.keys(none) as (keyof typeof none)[]) assert.equal(chromeStays({ ...none, [reason]: true }), true, reason);
});
