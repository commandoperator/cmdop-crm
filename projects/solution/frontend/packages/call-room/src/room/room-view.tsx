import { type ReactNode } from 'react';
import { Button } from '@djangocfg/ui-core/components';
import { Link2, Volume2, WifiOff } from 'lucide-react';
import { ControlBar } from '../stage/control-bar';
import { Stage } from '../stage/stage';
import { PersonTile } from '../ui/person-tile';
import type { RoomActions, RoomSnapshot } from './types';
import { useWakeLock } from './use-wake-lock';

/**
 * The connected room: top line (title, time, and for the host only that the call records), the stage, your own small
 * picture once someone else is here, banners, the control bar. Keeps the screen awake while connected.
 */
export function RoomView({ room, actions, video, width }: Readonly<{
  room: RoomSnapshot; actions: RoomActions; video?: (key: string) => ReactNode; width?: number;
}>) {
  useWakeLock(room.connection === 'connected');
  const alone = room.others.length === 0;
  return (
    <main className="cr-room relative flex h-dvh flex-col bg-neutral-950 text-white" aria-label="Call">
      <header className="flex items-center gap-3 px-4 pt-3 text-sm">
        <h1 className="min-w-0 truncate font-semibold">{room.title}</h1>
        {room.elapsed ? <span className="tabular-nums text-white/70">{room.elapsed}</span> : null}
        {room.host && room.recorded ? (
          <span className="ml-auto flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 text-xs">
            <span aria-hidden className="size-2 rounded-full bg-red-500" />Recording
          </span>
        ) : null}
      </header>

      <div className="relative min-h-0 flex-1">
        <Stage self={room.self} others={room.others} speakers={room.speakers} video={video} width={width} />
        {!alone ? (
          <div className="absolute right-4 top-4 h-28 w-40 rounded-xl shadow-lg ring-1 ring-white/25 max-[760px]:h-32 max-[760px]:w-24">
            <PersonTile size="small" name={room.self.name} label={`${room.self.name} (you)`} micOn={room.self.micOn}
              video={room.self.camOn ? video?.(`cam:${room.self.identity}`) : undefined} />
          </div>
        ) : null}
        <div className="pointer-events-none absolute inset-x-0 top-4 grid justify-items-center gap-2 px-4">
          {room.connection === 'reconnecting' ? (
            <p role="status" className="flex items-center gap-2 rounded-full bg-amber-500/90 px-4 py-1.5 text-sm text-black">
              <WifiOff aria-hidden className="size-4" />Reconnecting…
            </p>
          ) : null}
          {room.connection === 'connecting' ? <p role="status" className="rounded-full bg-white/15 px-4 py-1.5 text-sm">Connecting…</p> : null}
          {room.deviceProblem ? (
            <p role="status" className="rounded-full bg-white/15 px-4 py-1.5 text-sm">
              {room.deviceProblem === 'mic' ? 'Your microphone did not start. Check the browser’s permission.' : 'Your camera did not start. The call goes on without it.'}
            </p>
          ) : null}
          {room.audioBlocked && actions.onUnlockAudio ? (
            <Button size="lg" className="pointer-events-auto min-h-11 rounded-full shadow-lg" onClick={actions.onUnlockAudio}>
              <Volume2 aria-hidden />Tap to hear the call
            </Button>
          ) : null}
        </div>
        {alone && room.connection === 'connected' ? (
          <div className="absolute inset-x-0 bottom-14 grid justify-items-center gap-2 px-4 text-center">
            <p role="status" className="rounded-xl bg-black/60 px-4 py-2 text-sm">
              {room.host ? 'Waiting for the other person to join.' : 'You are here. The host will join shortly.'}
            </p>
            {room.host && actions.onCopyLink ? (
              <Button variant="secondary" onClick={actions.onCopyLink}><Link2 aria-hidden />Copy link</Button>
            ) : null}
            {room.host && actions.onFreeSeat ? <Button variant="secondary" onClick={actions.onFreeSeat}>Let another device join</Button> : null}
          </div>
        ) : null}
      </div>

      <ControlBar room={room} actions={actions} />
    </main>
  );
}
