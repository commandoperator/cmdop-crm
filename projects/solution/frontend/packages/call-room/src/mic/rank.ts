/** Pure rules for choosing a microphone without asking: what a device is, in what order to try them, what a measurement means. */

export type MicInfo = {
  /** `""` is the browser's own default (nothing enumerated, or a browser that hides the list). */
  id: string;
  label: string;
  /** Devices of one physical unit share a group; a failed "default" alias and its real device fail together. */
  group?: string;
};

export type MicKind = "communications" | "default" | "virtual" | "headset" | "builtin" | "other";

/** What the last good pick was. The id can change between sessions (iOS Safari, a cleared permission), the label rarely does. */
export type Remembered = { id: string; label: string };

/** Loopbacks, mixers and meeting-app taps: they open fine and carry nothing a person said. */
const VIRTUAL = /virtual|blackhole|soundflower|loopback|vb-?audio|cable (input|output)|voicemeeter|stereo mix|what u hear|monitor of|aggregate|\bobs\b|zoom ?audio|teams audio|krisp|\bnull\b/i;
const HEADSET = /headset|headphone|airpods|earbuds|earphone|buds|bluetooth|hands-?free|гарнитур|наушник/i;
const BUILTIN = /built-?in|internal|macbook|integrated|microphone array|встроенн/i;

/** Chrome prefixes the OS default's real name: "Default - MacBook Pro Microphone". */
function bare(label: string): string {
  return label.replace(/^(default|communications)\s*[-–]\s*/i, "");
}

export function kindOf(mic: MicInfo): MicKind {
  if (mic.id === "communications") return "communications";
  const label = bare(mic.label);
  if (VIRTUAL.test(label)) return "virtual";
  if (mic.id === "default") return "default";
  if (HEADSET.test(label)) return "headset";
  if (BUILTIN.test(label)) return "builtin";
  return "other";
}

/** Whether a device is a headset or earbuds: plugging one in mid-call is worth following. */
export function isHeadset(mic: MicInfo): boolean {
  return kindOf(mic) === "headset";
}

function matches(mic: MicInfo, saved: Remembered | null): boolean {
  if (!saved) return false;
  if (saved.id !== "" && mic.id === saved.id) return true;
  return saved.label !== "" && mic.label !== "" && bare(mic.label) === bare(saved.label);
}

const SCORE: Record<MicKind, number> = { communications: 99, default: 1, headset: 2, builtin: 3, other: 4, virtual: 5 };

/**
 * The order to try microphones in. The OS default first (it is what the person set), the last one that worked next; then a headset,
 * the built-in, anything else, and virtual devices last. "communications" is never tried: it is a Windows alias of another entry,
 * and it is the one that reports silence when the app does not own the call routing.
 */
export type RankOptions = {
  saved?: Remembered | null;
  exclude?: ReadonlySet<string>;
  /** A device that just appeared and was plugged in on purpose: it goes first. */
  prefer?: string;
};

export function rankMics(devices: MicInfo[], { saved = null, exclude = new Set(), prefer }: RankOptions = {}): MicInfo[] {
  const usable = devices.filter((mic) => mic.id !== "" && mic.id !== "communications" && !exclude.has(mic.id));
  const hasDefault = usable.some((mic) => mic.id === "default" && kindOf(mic) === "default");
  return usable
    .map((mic, index) => {
      const kind = kindOf(mic);
      // A remembered device that is a plain one outranks everything when there is no OS default to follow; otherwise it follows the default.
      if (prefer !== undefined && mic.id === prefer) return { mic, score: -1, index };
      const score = matches(mic, saved) && kind !== "virtual" ? (hasDefault ? 1.5 : 0) : SCORE[kind];
      return { mic, score, index };
    })
    .sort((a, b) => a.score - b.score || a.index - b.index)
    .map((entry) => entry.mic);
}

export type Verdict = "live" | "silent" | "failed" | "unjudged";

/** Below this peak (full scale is 1) the signal is digital silence or a dead capsule. Measured raw, without the browser's noise gate. */
export const SILENT_PEAK = 0.0003;

/** `null` means the meter could not run (a suspended audio context): the device opened, so it is accepted. */
export function verdictOf(peak: number | null): Verdict {
  if (peak === null) return "unjudged";
  return peak < SILENT_PEAK ? "silent" : "live";
}

export type Picked = { status: "picked"; mic: MicInfo; /** Every device opened but none carried a signal: this is the best-ranked one, kept anyway. */ quiet: boolean };
export type PickResult = Picked | { status: "none" };

export type PickOptions = {
  probe: (mic: MicInfo) => Promise<Verdict>;
  cancelled?: () => boolean;
  /** At most this many devices are measured; a long list must not hold the door. */
  limit?: number;
};

/**
 * Try the ranked devices until one carries a signal. When all of them are silent (a quiet room is plausible) the first that opened
 * is taken: something that opens beats nothing. `none` only when nothing opened at all.
 */
export async function autoPick(ranked: MicInfo[], { probe, cancelled = () => false, limit = 6 }: PickOptions): Promise<PickResult> {
  let quietest: MicInfo | null = null;
  const dead = new Set<string>();
  let tried = 0;
  for (const mic of ranked) {
    if (cancelled() || tried >= limit) break;
    if (mic.group && dead.has(mic.group)) continue;
    tried += 1;
    const verdict = await probe(mic);
    if (verdict === "live" || verdict === "unjudged") return { status: "picked", mic, quiet: false };
    if (mic.group) dead.add(mic.group);
    if (verdict === "silent" && quietest === null) quietest = mic;
  }
  return quietest ? { status: "picked", mic: quietest, quiet: true } : { status: "none" };
}

/** What a failed first open means to the person. Anything else (busy, hardware) is not a reason to stop looking. */
export type OpenFailure = "denied" | "none" | "other";

export function failureOf(error: unknown): OpenFailure {
  const name = typeof error === "object" && error !== null && "name" in error ? String((error as { name: unknown }).name) : "";
  if (name === "NotAllowedError" || name === "SecurityError" || name === "PermissionDeniedError") return "denied";
  if (name === "NotFoundError" || name === "DevicesNotFoundError") return "none";
  return "other";
}

/** After a devicechange: whether the call's microphone needs another look. */
export function needsRepick(args: { activeId: string | undefined; devices: MicInfo[]; known: ReadonlySet<string> }): boolean {
  const { activeId, devices, known } = args;
  const ids = new Set(devices.map((mic) => mic.id));
  // "default" follows the OS by itself; any other id that vanished is gone for good.
  if (activeId && activeId !== "default" && !ids.has(activeId)) return true;
  // A headset that was not there a moment ago: the person plugged it in to be heard through it.
  return devices.some((mic) => !known.has(mic.id) && isHeadset(mic));
}

/** Silence in a live call is normal until it is total and long: only a sustained digital zero is a dead microphone. */
export const DEAD_AFTER_MS = 10_000;

export function advanceSilence(elapsed: number, peak: number, dt: number): { elapsed: number; dead: boolean } {
  const next = peak < SILENT_PEAK / 10 ? elapsed + dt : 0;
  return { elapsed: next, dead: next >= DEAD_AFTER_MS };
}
