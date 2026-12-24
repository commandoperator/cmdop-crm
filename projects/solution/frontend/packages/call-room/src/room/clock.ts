// The call's clock. Pure: epoch milliseconds in, text and numbers out. No React, no internal imports, no date library:
// a call's length is `now - start` in UTC, so there is no calendar maths to lend one.

/** A remembered start is trusted only if the page was last seen this recently: a reload, not an old call on the same link. */
export const REMEMBER_MS = 2 * 60 * 1000;

/**
 * Server clock minus client clock, from a `Date` header. The header has one-second resolution (the server clock is somewhere in that
 * second, so +500 ms), and the answer left the server about half a round trip ago.
 */
export function serverOffset(header: string | null | undefined, sentAt: number, receivedAt: number): number {
  const served = header ? Date.parse(header) : Number.NaN;
  if (!Number.isFinite(served)) return 0;
  return served + 500 - (sentAt + receivedAt) / 2;
}

/** The earliest known start, or null. Anything that is not a finite number (a missing field, an unparsed date) is ignored. */
export function startOf(candidates: readonly (number | null | undefined)[]): number | null {
  let best: number | null = null;
  for (const value of candidates) {
    if (typeof value === "number" && Number.isFinite(value) && (best === null || value < best)) best = value;
  }
  return best;
}

/** Whole seconds the call has run, by a client clock `now` corrected by `offset`; never negative; null while the start is unknown. */
export function elapsedSeconds(start: number | null, now: number, offset: number): number | null {
  if (start === null) return null;
  return Math.max(0, Math.floor((now + offset - start) / 1000));
}

const two = (n: number) => String(n).padStart(2, "0");

/** `MM:SS` under an hour, `H:MM:SS` from one. */
export function formatElapsed(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  return h > 0 ? `${h}:${two(m)}:${two(s)}` : `${two(m)}:${two(s)}`;
}

/** What is kept in the tab between a reload: the start and when the page was last alive. */
export type Remembered = { start: number; seen: number };

export function packRemembered(value: Remembered): string {
  return JSON.stringify(value);
}

/** The remembered start, or null when there is none, it is unreadable, or the page was last seen too long ago. */
export function unpackRemembered(raw: string | null | undefined, now: number): number | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Partial<Remembered>;
    if (typeof value.start !== "number" || typeof value.seen !== "number") return null;
    if (!Number.isFinite(value.start) || now - value.seen > REMEMBER_MS || now < value.seen - REMEMBER_MS) return null;
    return value.start;
  } catch {
    return null;
  }
}

/**
 * One shared ticker. It wakes twice a second but tells its listeners only when the whole second changes, so a screen full of
 * consumers renders once a second, not once per wake. It runs only while somebody listens. `getSnapshot` is a primitive, safe for
 * `useSyncExternalStore`.
 */
export type ElapsedStore = {
  subscribe: (listener: () => void) => () => void;
  getSnapshot: () => number | null;
  /** The start or the offset changed: tell listeners now. */
  update: (start: number | null, offset: number) => void;
};

export function createElapsedStore(now: () => number = Date.now, wake: (tick: () => void) => () => void = defaultWake): ElapsedStore {
  let start: number | null = null;
  let offset = 0;
  let shown: number | null = null;
  const listeners = new Set<() => void>();
  let stop: (() => void) | null = null;

  const read = () => elapsedSeconds(start, now(), offset);
  const tick = () => {
    const next = read();
    if (next === shown) return;
    shown = next;
    for (const listener of listeners) listener();
  };

  return {
    subscribe(listener) {
      listeners.add(listener);
      if (stop === null) stop = wake(tick);
      return () => {
        listeners.delete(listener);
        if (listeners.size === 0) {
          stop?.();
          stop = null;
        }
      };
    },
    getSnapshot() {
      // Fresh at every read, so a first render is never one second behind; React re-renders only when the value differs.
      shown = read();
      return shown;
    },
    update(nextStart, nextOffset) {
      start = nextStart;
      offset = nextOffset;
      tick();
    },
  };
}

function defaultWake(tick: () => void): () => void {
  const id = setInterval(tick, 500);
  return () => clearInterval(id);
}
