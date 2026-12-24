// Adapted from django-cfg @djangocfg/widget-chat 0.1.85, src/chat/core/screen/pin.ts (MIT, © 2025 Reforms.ai,
// see LICENSE.widget-chat). Unchanged in substance.
//
// Whether the reader is "at the bottom", and whether the view should follow it. The scroller can change height without
// the content changing (an on-screen keyboard, a growing composer, a rotation): the bottom then moves away under a reader
// who never scrolled. These decide, without a DOM, whether that reader was at the bottom and so is taken back to it.

/** Distance from the newest message that still counts as "at the bottom" (px). */
export const PIN_THRESHOLD = 80;

/** How long after a focus or a viewport change the browser's own scrolling is not read as the reader leaving (ms). */
export const SETTLE_MS = 700;

export interface ScrollMetrics {
  readonly scrollHeight: number;
  readonly scrollTop: number;
  readonly clientHeight: number;
}

export function distanceFromBottom(m: ScrollMetrics): number {
  return Math.max(0, m.scrollHeight - m.scrollTop - m.clientHeight);
}

/** The reader's intent after a scroll event; while `settling` the scroll is the browser's, so the intent stands. */
export function nextPinned(previous: boolean, m: ScrollMetrics, settling: boolean, threshold: number = PIN_THRESHOLD): boolean {
  if (settling) return previous;
  return distanceFromBottom(m) <= threshold;
}
