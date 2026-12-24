import assert from "node:assert/strict";
import { test } from "node:test";

import { advanceSilence, autoPick, failureOf, isHeadset, kindOf, needsRepick, rankMics, verdictOf, type MicInfo, type Verdict } from "../src/mic/rank.ts";

const mic = (id: string, label: string, group?: string): MicInfo => ({ id, label, group });
const ids = (list: MicInfo[]) => list.map((m) => m.id);

const builtin = mic("b1", "MacBook Pro Microphone", "g-built");
const headset = mic("h1", "AirPods Pro Hands-Free", "g-head");
const blackhole = mic("v1", "BlackHole 2ch", "g-virt");
const osDefault = mic("default", "Default - MacBook Pro Microphone", "g-built");
const comms = mic("communications", "Communications - Realtek Audio", "g-built");

test("kindOf: aliases, virtual devices, headsets, built-in", () => {
  assert.equal(kindOf(comms), "communications");
  assert.equal(kindOf(osDefault), "default");
  assert.equal(kindOf(mic("default", "Default - BlackHole 16ch")), "virtual");
  assert.equal(kindOf(blackhole), "virtual");
  assert.equal(kindOf(mic("x", "OBS Virtual Camera Audio")), "virtual");
  assert.equal(kindOf(mic("x", "Jobs Studio USB Mic")), "other");
  assert.equal(kindOf(headset), "headset");
  assert.equal(kindOf(mic("x", "Гарнитура Bluetooth")), "headset");
  assert.equal(kindOf(builtin), "builtin");
  assert.equal(isHeadset(headset), true);
});

test("rankMics: never communications or an empty id, virtual last", () => {
  const ranked = rankMics([comms, blackhole, mic("", ""), builtin, headset]);
  assert.deepEqual(ids(ranked), ["h1", "b1", "v1"]);
});

test("rankMics: the OS default leads, then the remembered one, then headset before built-in", () => {
  const usb = mic("u1", "USB Podcast Mic");
  assert.deepEqual(ids(rankMics([builtin, headset, usb, osDefault], { saved: { id: "u1", label: "USB Podcast Mic" } })), ["default", "u1", "h1", "b1"]);
});

test("rankMics: with no OS default the remembered device leads, matched by label when the id changed", () => {
  const ranked = rankMics([builtin, headset], { saved: { id: "old-id-from-last-session", label: "MacBook Pro Microphone" } });
  assert.deepEqual(ids(ranked), ["b1", "h1"]);
});

test("rankMics: a remembered virtual device does not jump the queue", () => {
  assert.deepEqual(ids(rankMics([blackhole, builtin], { saved: { id: "v1", label: "BlackHole 2ch" } })), ["b1", "v1"]);
});

test("rankMics: exclude and prefer", () => {
  assert.deepEqual(ids(rankMics([builtin, headset, osDefault], { exclude: new Set(["default"]) })), ["h1", "b1"]);
  assert.deepEqual(ids(rankMics([builtin, headset, osDefault], { prefer: "h1" })), ["h1", "default", "b1"]);
});

test("verdictOf: a dead signal is silent, no meter is unjudged", () => {
  assert.equal(verdictOf(0), "silent");
  assert.equal(verdictOf(0.0001), "silent");
  assert.equal(verdictOf(0.01), "live");
  assert.equal(verdictOf(null), "unjudged");
});

function probeOf(results: Record<string, Verdict>, seen: string[] = []) {
  return async (m: MicInfo): Promise<Verdict> => {
    seen.push(m.id);
    return results[m.id] ?? "failed";
  };
}

test("autoPick: the first live device wins and the rest are not opened", async () => {
  const seen: string[] = [];
  const result = await autoPick([osDefault, builtin], { probe: probeOf({ default: "live", b1: "live" }, seen) });
  assert.deepEqual(result, { status: "picked", mic: osDefault, quiet: false });
  assert.deepEqual(seen, ["default"]);
});

test("autoPick: skips silent and failed devices to a working one", async () => {
  const result = await autoPick([blackhole, builtin, headset], { probe: probeOf({ v1: "silent", b1: "failed", h1: "live" }) });
  assert.deepEqual(result, { status: "picked", mic: headset, quiet: false });
});

test("autoPick: an unjudged device (no audio context yet) is accepted", async () => {
  const result = await autoPick([builtin], { probe: probeOf({ b1: "unjudged" }) });
  assert.equal(result.status, "picked");
});

test("autoPick: a dead alias and its real device share a group, so the twin is not measured again", async () => {
  const seen: string[] = [];
  const result = await autoPick([osDefault, builtin, headset], { probe: probeOf({ default: "silent", h1: "live" }, seen) });
  assert.deepEqual(seen, ["default", "h1"]);
  assert.deepEqual(result, { status: "picked", mic: headset, quiet: false });
});

test("autoPick: all silent keeps the best-ranked one as quiet; nothing opened is none", async () => {
  const quiet = await autoPick([builtin, headset], { probe: probeOf({ b1: "silent", h1: "silent" }) });
  assert.deepEqual(quiet, { status: "picked", mic: builtin, quiet: true });
  assert.deepEqual(await autoPick([builtin, headset], { probe: probeOf({}) }), { status: "none" });
  assert.deepEqual(await autoPick([], { probe: probeOf({}) }), { status: "none" });
});

test("autoPick: stops when cancelled and caps how many it measures", async () => {
  const seen: string[] = [];
  let stop = false;
  const cancelled = await autoPick([builtin, headset], {
    probe: async (m) => {
      seen.push(m.id);
      stop = true;
      return "failed";
    },
    cancelled: () => stop,
  });
  assert.deepEqual(seen, ["b1"]);
  assert.equal(cancelled.status, "none");

  const many = Array.from({ length: 10 }, (_, i) => mic(`m${i}`, `Mic ${i}`));
  const capped: string[] = [];
  await autoPick(many, { probe: probeOf({}, capped), limit: 3 });
  assert.equal(capped.length, 3);
});

test("failureOf: permission and absence are told apart from a busy device", () => {
  assert.equal(failureOf({ name: "NotAllowedError" }), "denied");
  assert.equal(failureOf({ name: "NotFoundError" }), "none");
  assert.equal(failureOf({ name: "NotReadableError" }), "other");
  assert.equal(failureOf(null), "other");
});

test("needsRepick: an unplugged active device, a new headset; not the OS default or a plain addition", () => {
  const known = new Set(["b1", "u1"]);
  assert.equal(needsRepick({ activeId: "u1", devices: [builtin], known }), true);
  assert.equal(needsRepick({ activeId: "default", devices: [builtin], known }), false);
  assert.equal(needsRepick({ activeId: "b1", devices: [builtin, headset], known }), true);
  assert.equal(needsRepick({ activeId: "b1", devices: [builtin, mic("u2", "USB Mic")], known }), false);
  assert.equal(needsRepick({ activeId: undefined, devices: [builtin], known }), false);
});

test("advanceSilence: only a long digital zero is dead; any signal resets", () => {
  let state = { elapsed: 0, dead: false };
  for (let i = 0; i < 9; i++) state = advanceSilence(state.elapsed, 0, 1000);
  assert.equal(state.dead, false);
  state = advanceSilence(state.elapsed, 0, 1000);
  assert.equal(state.dead, true);
  state = advanceSilence(state.elapsed, 0.002, 1000);
  assert.deepEqual(state, { elapsed: 0, dead: false });
});
