/**
 * What is on the stage, decided without React or the DOM so it can be tested with plain values. Tiles are named by a key:
 * `cam:<identity>` for a camera, `share:<identity>` for a screen share. Only other people are listed; your own picture is the
 * thumbnail (or the whole stage while you are alone).
 */

export type StageChoice = "auto" | "speaker" | "grid";

export const cameraKey = (identity: string): string => `cam:${identity}`;
export const shareKey = (identity: string): string => `share:${identity}`;

export type StageLayout =
  /** Nobody else is here: your own picture fills the stage. */
  | { kind: "alone" }
  /** One tile fills the stage; `strip` are the others, small. */
  | { kind: "focus"; main: string; strip: string[] }
  /** Equal tiles, paged by the view. */
  | { kind: "grid"; keys: string[] };

export type LayoutInput = {
  /** Identities of the other people in the room. */
  others: readonly string[];
  /** Identities of the other people sharing a screen. */
  shares: readonly string[];
  /** The tile the seat pinned (a key), if any. */
  pin: string | null;
  /** The held active speaker's identity (see `holdSpeaker`). */
  speaker: string | null;
  choice: StageChoice;
};

/**
 * Who is on the stage. A pin always wins; a screen share takes the stage next (the first one); alone is alone; one other fills
 * it; two others follow the speaker; three or more are a grid, unless the seat chose Speaker. A pin of someone who left is ignored.
 */
export function layoutFor({ others, shares, pin, speaker, choice }: LayoutInput): StageLayout {
  const cameras = others.map(cameraKey);
  const screens = shares.map(shareKey);
  const everything = [...screens, ...cameras];
  const main = pin !== null && everything.includes(pin) ? pin : (screens[0] ?? null);
  if (main !== null) return { kind: "focus", main, strip: everything.filter((key) => key !== main) };
  if (others.length === 0) return { kind: "alone" };
  const [first] = cameras;
  if (first !== undefined && cameras.length === 1) return { kind: "focus", main: first, strip: [] };
  const follow = choice === "speaker" || (choice === "auto" && others.length === 2);
  if (!follow) return { kind: "grid", keys: cameras };
  const lead = speaker !== null && others.includes(speaker) ? cameraKey(speaker) : (first ?? "");
  return { kind: "focus", main: lead, strip: cameras.filter((key) => key !== lead) };
}

/** How long a new speaker must keep the floor before the stage follows. */
export const SPEAKER_HOLD_MS = 1500;

export type SpeakerState = { current: string | null; candidate: string | null; since: number };
export const NO_SPEAKER: SpeakerState = { current: null, candidate: null, since: 0 };

/**
 * The speaker the stage follows. The loudest other person becomes the speaker only after holding it for `SPEAKER_HOLD_MS`
 * (the first ever speaker at once), silence keeps the last speaker, and `frozen` (a share or a pin owns the stage) changes
 * nothing. Returns `prev` itself when nothing changed, so a poll costs no render.
 */
export function holdSpeaker(prev: SpeakerState, speakers: readonly string[], now: number, frozen = false, holdMs = SPEAKER_HOLD_MS): SpeakerState {
  if (frozen) return prev;
  const top = speakers[0] ?? null;
  if (top === null || top === prev.current) return prev.candidate === null ? prev : { ...prev, candidate: null };
  if (prev.current === null) return { current: top, candidate: null, since: now };
  if (prev.candidate !== top) return { ...prev, candidate: top, since: now };
  if (now - prev.since >= holdMs) return { current: top, candidate: null, since: now };
  return prev;
}

/** Tiles per page by the width of the stage: a phone, a tablet, a desktop. */
export function pageSize(width: number): number {
  if (width < 640) return 4;
  if (width < 1024) return 9;
  return 16;
}

export function pagesOf<T>(items: readonly T[], size: number): T[][] {
  const per = Math.max(1, Math.floor(size));
  const pages: T[][] = [];
  for (let at = 0; at < items.length; at += per) pages.push(items.slice(at, at + per));
  return pages;
}

/** A page number kept inside 0..count-1 (the pages shrink when people leave). */
export function clampPage(page: number, count: number): number {
  return Math.min(Math.max(0, page), Math.max(0, count - 1));
}

export type Corner = "tl" | "tr" | "bl" | "br";
export const CORNERS: readonly Corner[] = ["tr", "br", "bl", "tl"];

export function isCorner(value: unknown): value is Corner {
  return value === "tl" || value === "tr" || value === "bl" || value === "br";
}

/** The corner nearest to where a dropped thumbnail's centre is, inside a box. */
export function snapCorner(centreX: number, centreY: number, boxW: number, boxH: number): Corner {
  const vertical = centreY < boxH / 2 ? "t" : "b";
  const horizontal = centreX < boxW / 2 ? "l" : "r";
  return `${vertical}${horizontal}` as Corner;
}

/** Where a thumbnail of `w` by `h` sits for a corner, as its top-left point inside a box. */
export function cornerPoint(corner: Corner, boxW: number, boxH: number, w: number, h: number): { x: number; y: number } {
  return { x: corner.endsWith("l") ? 0 : Math.max(0, boxW - w), y: corner.startsWith("t") ? 0 : Math.max(0, boxH - h) };
}

/** The next corner when the seat moves the thumbnail without dragging it. */
export function nextCorner(corner: Corner): Corner {
  const at = CORNERS.indexOf(corner);
  return CORNERS[(at + 1) % CORNERS.length] ?? "tr";
}

/** What can keep the top pill and the bar on screen while nothing is moving. */
export type ChromeReasons = { alone: boolean; reconnecting: boolean; sheetOpen: boolean; banner: boolean; pending: boolean };

/** True when any reason says the chrome must stay. */
export function chromeStays(reasons: ChromeReasons): boolean {
  return reasons.alone || reasons.reconnecting || reasons.sheetOpen || reasons.banner || reasons.pending;
}
