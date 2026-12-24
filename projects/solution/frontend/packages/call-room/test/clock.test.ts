import assert from "node:assert/strict";
import { test } from "node:test";

import { REMEMBER_MS, createElapsedStore, elapsedSeconds, formatElapsed, packRemembered, serverOffset, startOf, unpackRemembered } from "../src/room/clock.ts";

test("formatElapsed: MM:SS under an hour, H:MM:SS from one", () => {
  assert.equal(formatElapsed(0), "00:00");
  assert.equal(formatElapsed(59), "00:59");
  assert.equal(formatElapsed(247), "04:07");
  assert.equal(formatElapsed(3599), "59:59");
  assert.equal(formatElapsed(3600), "1:00:00");
  assert.equal(formatElapsed(3600 + 4 * 60 + 7), "1:04:07");
  assert.equal(formatElapsed(10 * 3600 + 5), "10:00:05");
  assert.equal(formatElapsed(-4), "00:00");
});

test("the start is the earliest valid candidate", () => {
  assert.equal(startOf([]), null);
  assert.equal(startOf([null, undefined, Number.NaN]), null);
  assert.equal(startOf([5000, 3000, null, 9000]), 3000);
});

test("elapsed is corrected by the server offset and never negative", () => {
  const start = Date.UTC(2026, 10, 8, 12, 0, 0);
  // The client clock is 3 minutes slow: the offset adds them back.
  const slow = start + 65_000 - 180_000;
  assert.equal(elapsedSeconds(start, slow, 180_000), 65);
  // A start a moment in the "future" (clocks within a second) shows zero, not a minus sign.
  assert.equal(elapsedSeconds(start, start - 800, 0), 0);
  assert.equal(elapsedSeconds(null, start, 0), null);
});

test("serverOffset reads a Date header and survives a missing one", () => {
  const sent = Date.UTC(2026, 10, 8, 12, 0, 10, 0);
  // Server says 12:05:00 while the client thinks 12:00:10..12:00:10.400 -> about 4m49.8s ahead.
  const offset = serverOffset("Sun, 08 Nov 2026 12:05:00 GMT", sent, sent + 400);
  assert.equal(offset, Date.UTC(2026, 10, 8, 12, 5, 0) + 500 - (sent + 200));
  assert.equal(serverOffset(null, sent, sent), 0);
  assert.equal(serverOffset("not a date", sent, sent), 0);
});

test("a remembered start survives a reload and is dropped when stale or broken", () => {
  const now = 1_000_000_000;
  const raw = packRemembered({ start: now - 600_000, seen: now - 5_000 });
  assert.equal(unpackRemembered(raw, now), now - 600_000);
  assert.equal(unpackRemembered(packRemembered({ start: 1, seen: now - REMEMBER_MS - 1 }), now), null);
  assert.equal(unpackRemembered("{", now), null);
  assert.equal(unpackRemembered('{"start":"x","seen":1}', now), null);
  assert.equal(unpackRemembered(null, now), null);
});

test("the store tells listeners once per whole second, only while someone listens", () => {
  let clock = 10_000;
  const timer: { tick: (() => void) | null } = { tick: null };
  let running = 0;
  const store = createElapsedStore(
    () => clock,
    (tick) => {
      timer.tick = tick;
      running += 1;
      return () => {
        running -= 1;
        timer.tick = null;
      };
    },
  );
  store.update(0, 0);
  assert.equal(store.getSnapshot(), 10);

  let calls = 0;
  const off = store.subscribe(() => (calls += 1));
  assert.equal(running, 1);
  clock = 10_400;
  timer.tick?.();
  assert.equal(calls, 0, "still second 10");
  clock = 11_000;
  timer.tick?.();
  assert.equal(calls, 1);
  assert.equal(store.getSnapshot(), 11);
  clock = 11_500;
  timer.tick?.();
  assert.equal(calls, 1);

  store.update(5_000, 0);
  assert.equal(calls, 2, "a new start is announced at once");
  assert.equal(store.getSnapshot(), 6);

  off();
  assert.equal(running, 0, "no listeners, no timer");
});
