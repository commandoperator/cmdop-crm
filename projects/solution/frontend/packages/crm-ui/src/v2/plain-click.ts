import type { MouseEvent } from 'react';

/** A click for the app's router. One with a modifier key or the middle button stays the browser's (new tab). */
export function plainClick(event: MouseEvent) {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && !event.defaultPrevented;
}
