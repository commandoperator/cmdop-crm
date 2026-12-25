"use client";

import { useCallback, useEffect, useState } from 'react';
import { createLocalVideoTrack, VideoPresets, type LocalVideoTrack } from 'livekit-client';
import { readMic, writeMic } from '../mic/memory';
import { rankMics, type MicInfo } from '../mic/rank';

/**
 * The device check before a call: asks for the microphone once (its name is hidden until then), lists the microphones
 * best first, and shows the camera only when it is asked for. Everything it opened is closed when the check goes away;
 * the room opens its own.
 */
export function useDevices(): Readonly<{
  micOn: boolean; camOn: boolean; mics: readonly MicInfo[]; micId?: string; camera: LocalVideoTrack | null;
  toggleMic: () => void; toggleCamera: () => void; pickMic: (id: string) => void;
}> {
  const [micOn, setMicOn] = useState(true);
  const [wantsCamera, setWantsCamera] = useState(false);
  const [mics, setMics] = useState<readonly MicInfo[]>([]);
  const [micId, setMicId] = useState<string>();
  const [camera, setCamera] = useState<LocalVideoTrack | null>(null);

  useEffect(() => {
    let gone = false;
    const look = async () => {
      const media = navigator.mediaDevices;
      if (!media) { setMicOn(false); return; }
      try {
        const stream = await media.getUserMedia({ audio: true });
        for (const track of stream.getTracks()) track.stop();
      } catch {
        // Refused or missing: the person may still join and listen.
        if (!gone) setMicOn(false);
        return;
      }
      const devices = await media.enumerateDevices().catch(() => []);
      if (gone) return;
      const ranked = rankMics(devices.filter((device) => device.kind === 'audioinput')
        .map((device) => ({ id: device.deviceId, label: device.label || 'Microphone', group: device.groupId })), { saved: readMic() });
      setMics(ranked);
      setMicId(ranked[0]?.id);
    };
    void look();
    return () => { gone = true; };
  }, []);

  useEffect(() => {
    if (!wantsCamera) return;
    let gone = false;
    let open: LocalVideoTrack | null = null;
    createLocalVideoTrack({ resolution: VideoPresets.h720.resolution }).then((track) => {
      if (gone) { track.stop(); return; }
      open = track;
      setCamera(track);
    }, () => { if (!gone) setWantsCamera(false); });
    return () => { gone = true; open?.stop(); setCamera(null); };
  }, [wantsCamera]);

  const pickMic = useCallback((id: string) => {
    setMicId(id);
    const mic = mics.find((candidate) => candidate.id === id);
    if (mic) writeMic({ id: mic.id, label: mic.label });
  }, [mics]);
  return {
    micOn, camOn: wantsCamera, mics, micId, camera, pickMic,
    toggleMic: useCallback(() => setMicOn((on) => !on), []),
    toggleCamera: useCallback(() => setWantsCamera((on) => !on), []),
  };
}
