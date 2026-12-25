"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ConnectionState, Room, RoomEvent, Track, VideoPresets, type Participant, type RemoteTrack, type TrackPublication } from 'livekit-client';
import { elapsedSeconds, formatElapsed, startOf } from '../room/clock';
import type { RoomActions, RoomSnapshot } from '../room/types';
import { holdSpeaker, NO_SPEAKER, type SpeakerState } from '../stage/model';
import type { EndKind } from '../join/screens';
import { endOf, snapshotOf } from './snapshot';
import { TrackVideo } from './track-video';

export type LiveSeat = Readonly<{ serverUrl: string; token: string }>;
export type LiveOptions = Readonly<{
  title: string; host: boolean; recorded?: boolean;
  micOn: boolean; camOn: boolean; micId?: string;
  /** The room is over for this browser; the reason as an end screen. Called once. */
  onClosed: (kind: Extract<EndKind, 'left' | 'ended' | 'offline'>) => void;
  /** The host ends the call for everyone: the caller asks the server, LiveKit then closes the room. */
  onEnd?: () => void;
  onCopyLink?: () => void;
  onFreeSeat?: () => void;
}>;

const connectionOf = (state: ConnectionState) =>
  state === ConnectionState.Connected ? 'connected' : state === ConnectionState.Connecting || state === ConnectionState.Disconnected ? 'connecting' : 'reconnecting';

/** Everything after which the picture may differ. The snapshot is always read afresh from the room, never patched. */
const CHANGES = [
  RoomEvent.ConnectionStateChanged, RoomEvent.ParticipantConnected, RoomEvent.ParticipantDisconnected, RoomEvent.ParticipantNameChanged,
  RoomEvent.TrackSubscribed, RoomEvent.TrackUnsubscribed, RoomEvent.TrackMuted, RoomEvent.TrackUnmuted, RoomEvent.TrackPublished,
  RoomEvent.TrackUnpublished, RoomEvent.LocalTrackPublished, RoomEvent.LocalTrackUnpublished, RoomEvent.ActiveSpeakersChanged,
  RoomEvent.AudioPlaybackStatusChanged,
] as const;

/** Joins the room of `seat` and keeps `RoomView` fed. Leaves when the component goes away. */
export function useLiveRoom(seat: LiveSeat, options: LiveOptions): Readonly<{
  snapshot: RoomSnapshot; actions: RoomActions; video: (key: string) => ReactNode;
}> {
  const latest = useRef(options);
  useEffect(() => { latest.current = options; });
  const [room] = useState(() => new Room({
    adaptiveStream: true, dynacast: true,
    videoCaptureDefaults: { resolution: VideoPresets.h720.resolution },
    audioCaptureDefaults: { deviceId: options.micId, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  }));
  const [, redraw] = useState(0);
  const [deviceProblem, setDeviceProblem] = useState<'mic' | 'camera' | null>(null);
  const [speaker, setSpeaker] = useState<SpeakerState>(NO_SPEAKER);
  const [now, setNow] = useState(() => Date.now());
  const [offset, setOffset] = useState(0);

  const microphone = useCallback(async (on: boolean) => {
    try {
      await room.localParticipant.setMicrophoneEnabled(on);
      setDeviceProblem((problem) => (problem === 'mic' ? null : problem));
    } catch { setDeviceProblem('mic'); }
  }, [room]);
  const camera = useCallback(async (on: boolean) => {
    try {
      await room.localParticipant.setCameraEnabled(on);
      setDeviceProblem((problem) => (problem === 'camera' ? null : problem));
    } catch { setDeviceProblem('camera'); }
  }, [room]);

  useEffect(() => {
    let gone = false;
    const change = () => redraw((count) => count + 1);
    const speaking = () => setSpeaker((before) => holdSpeaker(before, othersSpeaking(room), Date.now()));
    // Remote sound plays from elements outside React: a picture that is redrawn must not cut a voice.
    const sounds = new Map<string, HTMLMediaElement>();
    const play = (track: RemoteTrack) => {
      if (track.kind !== Track.Kind.Audio || !track.sid || sounds.has(track.sid)) return;
      const element = track.attach();
      element.hidden = true;
      document.body.appendChild(element);
      sounds.set(track.sid, element);
    };
    const silence = (track: RemoteTrack) => {
      if (track.kind !== Track.Kind.Audio || !track.sid) return;
      track.detach();
      sounds.get(track.sid)?.remove();
      sounds.delete(track.sid);
    };
    const closed = (reason?: number) => { if (!gone) latest.current.onClosed(endOf(reason)); };
    for (const event of CHANGES) room.on(event, change);
    room.on(RoomEvent.ActiveSpeakersChanged, speaking).on(RoomEvent.TrackSubscribed, play).on(RoomEvent.TrackUnsubscribed, silence)
      .on(RoomEvent.Disconnected, closed);

    // Strict mode mounts twice: the first mount is dropped before it ever connects.
    const start = setTimeout(async () => {
      try {
        await room.connect(seat.serverUrl, seat.token);
      } catch {
        closed();
        return;
      }
      if (gone) return;
      const joined = room.localParticipant.joinedAt?.getTime();
      if (joined) setOffset(joined - Date.now());
      if (latest.current.micOn) await microphone(true);
      if (!gone && latest.current.camOn) await camera(true);
    }, 0);
    // The clock, and a speaker who has kept talking long enough to take the stage.
    const clock = setInterval(() => { setNow(Date.now()); speaking(); }, 1000);
    return () => {
      gone = true;
      clearTimeout(start);
      clearInterval(clock);
      for (const event of CHANGES) room.off(event, change);
      room.off(RoomEvent.ActiveSpeakersChanged, speaking).off(RoomEvent.TrackSubscribed, play).off(RoomEvent.TrackUnsubscribed, silence)
        .off(RoomEvent.Disconnected, closed);
      for (const element of sounds.values()) element.remove();
      void room.disconnect();
    };
  }, [room, seat.serverUrl, seat.token, microphone, camera]);

  const people: Participant[] = [room.localParticipant, ...room.remoteParticipants.values()];
  const connected = room.state === ConnectionState.Connected;
  const seconds = elapsedSeconds(startOf(people.map((person) => person.joinedAt?.getTime())), now, offset);
  const snapshot = snapshotOf({
    title: options.title, host: options.host, recorded: options.recorded ?? false, connection: connectionOf(room.state),
    self: room.localParticipant, others: [...room.remoteParticipants.values()], speakers: speaker.current ? [speaker.current] : [],
    elapsed: connected && seconds !== null ? formatElapsed(seconds) : undefined,
    audioBlocked: connected && !room.canPlaybackAudio, deviceProblem,
  });

  const { onEnd, onCopyLink, onFreeSeat } = options;
  const actions = useMemo<RoomActions>(() => ({
    onMic: () => void microphone(!room.localParticipant.isMicrophoneEnabled),
    onCamera: () => void camera(!room.localParticipant.isCameraEnabled),
    // Closing the browser's own window picker is a change of mind, not a failure.
    onShare: () => void room.localParticipant.setScreenShareEnabled(!room.localParticipant.isScreenShareEnabled).catch(() => undefined),
    onLeave: () => void room.disconnect(),
    onUnlockAudio: () => void room.startAudio().catch(() => undefined),
    onEnd, onCopyLink, onFreeSeat,
  }), [room, microphone, camera, onEnd, onCopyLink, onFreeSeat]);

  const video = (key: string): ReactNode => {
    const share = key.startsWith('share:');
    const identity = key.slice(key.indexOf(':') + 1);
    const person = people.find((candidate) => candidate.identity === identity);
    const publication: TrackPublication | undefined = person?.getTrackPublication(share ? Track.Source.ScreenShare : Track.Source.Camera);
    const track = publication?.track;
    if (!track || publication.isMuted) return undefined;
    return <TrackVideo track={track} mirror={person === room.localParticipant && !share} fit={share ? 'contain' : 'cover'} />;
  };
  return { snapshot, actions, video };
}

function othersSpeaking(room: Room): string[] {
  return room.activeSpeakers.filter((person) => person !== room.localParticipant).map((person) => person.identity);
}
