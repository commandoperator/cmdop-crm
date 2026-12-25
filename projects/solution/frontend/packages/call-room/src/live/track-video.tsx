"use client";

import { useEffect, useRef } from 'react';
import type { Track } from 'livekit-client';

/** One picture. Always muted: sound is played apart from it. Your own camera is mirrored, as in a mirror; a shared screen is shown whole. */
export function TrackVideo({ track, mirror = false, fit }: Readonly<{ track: Track; mirror?: boolean; fit: 'cover' | 'contain' }>) {
  const element = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    const node = element.current;
    if (!node) return;
    track.attach(node);
    return () => { track.detach(node); };
  }, [track]);
  return (
    <video ref={element} autoPlay playsInline muted aria-hidden tabIndex={-1}
      className={`absolute inset-0 size-full ${fit === 'cover' ? 'object-cover' : 'bg-black object-contain'} ${mirror ? '-scale-x-100' : ''}`} />
  );
}
