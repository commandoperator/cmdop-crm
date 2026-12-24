import { Button } from '@djangocfg/ui-core/components';
import { Mic, MicOff, MonitorUp, PhoneOff, Video, VideoOff } from 'lucide-react';
import type { RoomActions, RoomSnapshot } from '../room/types';

/** Mic, camera, screen (where the device can share), leave; the host may also end the call for everyone. */
export function ControlBar({ room, actions, canShare = true }: Readonly<{ room: RoomSnapshot; actions: RoomActions; canShare?: boolean }>) {
  const round = 'size-12 rounded-full';
  return (
    <div role="toolbar" aria-label="Call controls" className="flex items-center justify-center gap-3 p-3">
      {actions.onMic ? (
        <Button variant={room.self.micOn ? 'secondary' : 'destructive'} size="icon" className={round} aria-pressed={!room.self.micOn}
          aria-label={room.self.micOn ? 'Mute' : 'Unmute'} onClick={actions.onMic}>
          {room.self.micOn ? <Mic aria-hidden /> : <MicOff aria-hidden />}
        </Button>
      ) : null}
      {actions.onCamera ? (
        <Button variant="secondary" size="icon" className={round} aria-pressed={room.self.camOn}
          aria-label={room.self.camOn ? 'Turn camera off' : 'Turn camera on'} onClick={actions.onCamera}>
          {room.self.camOn ? <Video aria-hidden /> : <VideoOff aria-hidden />}
        </Button>
      ) : null}
      {canShare && actions.onShare ? (
        <Button variant="secondary" size="icon" className={`${round} max-[760px]:hidden`} aria-pressed={Boolean(room.self.sharing)}
          aria-label={room.self.sharing ? 'Stop sharing' : 'Share screen'} onClick={actions.onShare}>
          <MonitorUp aria-hidden />
        </Button>
      ) : null}
      {actions.onLeave ? (
        <Button variant="destructive" className="h-12 rounded-full px-5" onClick={actions.onLeave}>
          <PhoneOff aria-hidden />Leave
        </Button>
      ) : null}
      {room.host && actions.onEnd ? (
        <Button variant="ghost" className="h-12 rounded-full bg-white/10 px-5 text-white hover:bg-white/20 hover:text-white" onClick={actions.onEnd}>End for everyone</Button>
      ) : null}
    </div>
  );
}
