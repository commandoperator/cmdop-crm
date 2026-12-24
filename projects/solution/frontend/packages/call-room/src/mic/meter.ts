import { autoPick, failureOf, rankMics, verdictOf, type MicInfo, type OpenFailure, type PickResult, type Verdict } from "./rank";
import { readMic } from "./memory";

type ContextCtor = typeof AudioContext;

function audioContextCtor(): ContextCtor | undefined {
  if (typeof window === "undefined") return undefined;
  return window.AudioContext ?? (window as unknown as { webkitAudioContext?: ContextCtor }).webkitAudioContext;
}

/** The loudest sample seen over `ms`, or `null` when the browser will not run audio here (no gesture yet: the context stays suspended). */
export async function measurePeak(track: MediaStreamTrack, ms: number, isCancelled: () => boolean = () => false): Promise<number | null> {
  const Ctor = audioContextCtor();
  if (!Ctor) return null;
  let context: AudioContext | null = null;
  try {
    context = new Ctor();
    if (context.state !== "running") await context.resume().catch(() => undefined);
    if (context.state !== "running") return null;
    const analyser = context.createAnalyser();
    analyser.fftSize = 2048;
    context.createMediaStreamSource(new MediaStream([track])).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    let peak = 0;
    const end = performance.now() + ms;
    while (performance.now() < end && !isCancelled()) {
      await new Promise((resolve) => setTimeout(resolve, 60));
      analyser.getFloatTimeDomainData(samples);
      for (const sample of samples) peak = Math.max(peak, Math.abs(sample));
    }
    return peak;
  } catch {
    return null;
  } finally {
    void context?.close().catch(() => undefined);
  }
}

/** Raw capture: the browser's noise gate would turn a quiet room into digital silence and make a good microphone look dead. */
const RAW = { echoCancellation: false, noiseSuppression: false, autoGainControl: false } as const;

export const PROBE_MS = 600;

/** Open one device, listen briefly, release it. Releasing matters: Android allows one capture at a time, and the room reopens it itself. */
export async function probeMic(mic: MicInfo, isCancelled: () => boolean = () => false, existing?: MediaStream): Promise<Verdict> {
  let stream = existing;
  try {
    stream ??= await navigator.mediaDevices.getUserMedia({ audio: mic.id === "" ? RAW : { ...RAW, deviceId: { exact: mic.id } } });
    const track = stream.getAudioTracks()[0];
    if (!track || track.readyState !== "live") return "failed";
    const peak = await measurePeak(track, PROBE_MS, isCancelled);
    // The OS has muted it (a hardware switch, a privacy toggle): opened, but nothing will ever come.
    if (track.muted && peak !== null) return "silent";
    return verdictOf(peak);
  } catch {
    return "failed";
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
  }
}

export function listMics(devices: MediaDeviceInfo[]): MicInfo[] {
  return devices.filter((device) => device.kind === "audioinput" && device.deviceId !== "").map((device) => ({ id: device.deviceId, label: device.label, group: device.groupId || undefined }));
}

export type DoorOutcome = { kind: "picked"; mic: MicInfo; quiet: boolean } | { kind: "none" } | { kind: "denied" };

/**
 * The door's whole job: the first open doubles as the permission request and as the first measurement, then the ranked list is
 * walked until one carries a signal. Only the browser's own permission prompt can appear.
 */
export async function pickAtDoor(isCancelled: () => boolean): Promise<DoorOutcome> {
  const devices = navigator.mediaDevices;
  if (!devices?.getUserMedia) return { kind: "none" };

  let first: MediaStream | undefined;
  let firstFailure: OpenFailure | null = null;
  try {
    first = await devices.getUserMedia({ audio: RAW });
  } catch (error) {
    firstFailure = failureOf(error);
  }
  if (firstFailure === "denied") return { kind: "denied" };
  if (firstFailure === "none") return { kind: "none" };
  if (isCancelled()) {
    first?.getTracks().forEach((track) => track.stop());
    return { kind: "none" };
  }
  const firstId = first?.getAudioTracks()[0]?.getSettings().deviceId;

  // Labels exist only now that a device was granted (iOS and Android return an empty list or blank labels before).
  const listed = listMics(await devices.enumerateDevices().catch(() => []));
  const ranked = rankMics(listed, { saved: readMic() });
  // Nothing enumerated, or a browser that hides the list: the browser's own default is the only candidate.
  const candidates = ranked.length > 0 ? ranked : [{ id: "", label: "" }];

  let reusable = first;
  const result: PickResult = await autoPick(candidates, {
    cancelled: isCancelled,
    probe: (mic) => {
      const pre = reusable;
      reusable = undefined;
      const fits = pre !== undefined && (mic.id === "" || mic.id === firstId);
      // A stream opened for another device is released before the next one opens.
      if (pre && !fits) pre.getTracks().forEach((track) => track.stop());
      return probeMic(mic, isCancelled, fits ? pre : undefined);
    },
  });
  reusable?.getTracks().forEach((track) => track.stop());
  return result.status === "picked" ? { kind: "picked", mic: result.mic, quiet: result.quiet } : { kind: "none" };
}

/** One audio context kept for a whole call: the sampler behind the dead-microphone watch. Follows the track when the room swaps it. */
export function createLiveMeter() {
  let context: AudioContext | null = null;
  let analyser: AnalyserNode | null = null;
  let source: MediaStreamAudioSourceNode | null = null;
  let boundTo: string | null = null;
  let samples: Float32Array<ArrayBuffer> | null = null;

  /** The loudest sample in the latest window, or `null` when audio cannot run here. */
  function peak(track: MediaStreamTrack): number | null {
    const Ctor = audioContextCtor();
    if (!Ctor) return null;
    try {
      context ??= new Ctor();
      if (context.state !== "running") {
        void context.resume().catch(() => undefined);
        return null;
      }
      if (!analyser || boundTo !== track.id) {
        source?.disconnect();
        analyser = context.createAnalyser();
        analyser.fftSize = 2048;
        samples = new Float32Array(analyser.fftSize);
        source = context.createMediaStreamSource(new MediaStream([track]));
        source.connect(analyser);
        boundTo = track.id;
        return null;
      }
      if (!samples) return null;
      analyser.getFloatTimeDomainData(samples);
      let max = 0;
      for (const sample of samples) max = Math.max(max, Math.abs(sample));
      return max;
    } catch {
      return null;
    }
  }

  function close() {
    source?.disconnect();
    void context?.close().catch(() => undefined);
    context = null;
    analyser = null;
    source = null;
    boundTo = null;
  }

  return { peak, close };
}
