import type { Remembered } from "./rank";

const KEY = "crm.call.mic";

/** The microphone that last carried a signal on this device. A storage that refuses means nothing is remembered. */
export function readMic(): Remembered | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return null;
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null) return null;
    const { id, label } = value as Record<string, unknown>;
    return typeof id === "string" && typeof label === "string" ? { id, label } : null;
  } catch {
    return null;
  }
}

export function writeMic(mic: Remembered): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(mic));
  } catch {
    // Not remembered; the next visit looks again.
  }
}
