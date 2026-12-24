"use client";

import { useEffect } from "react";

/**
 * Keeps the screen awake while `active`. The browser drops the lock whenever the page is hidden, so it is asked for again on
 * return. A browser without the API, or a refusal (low battery), leaves the screen to its own timeout: the call still works.
 */
export function useWakeLock(active: boolean): void {
  useEffect(() => {
    if (!active || typeof navigator === "undefined" || !("wakeLock" in navigator)) return;
    let sentinel: WakeLockSentinel | null = null;
    let stopped = false;

    const request = async () => {
      try {
        const next = await navigator.wakeLock.request("screen");
        if (stopped) void next.release();
        else sentinel = next;
      } catch {
        // Refused: nothing to do but carry on without it.
      }
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") void request();
    };

    void request();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      document.removeEventListener("visibilitychange", onVisible);
      void sentinel?.release();
    };
  }, [active]);
}
