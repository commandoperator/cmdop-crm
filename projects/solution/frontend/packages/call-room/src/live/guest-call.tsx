"use client";

import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { doorFor, readJoinAnswer, type DoorEvent, type LinkKind } from '../door';
import { GuestFormStep, InviteStep, ReadyStep, type GuestForm } from '../join/pre-join';
import { EndScreen, WaitingScreen, type EndKind } from '../join/screens';
import { LiveRoom } from './live-room';
import { TrackVideo } from './track-video';
import { useDevices } from './use-devices';
import type { LiveSeat } from './use-live-room';

/** A second device asks again this often. The server counts the asks of an address (20 in ten minutes by default). */
export const WAIT_AGAIN_MS = 40_000;

/**
 * A guest's whole way: the link, who they are (a general link), the device check, the call, the end. `join` asks the
 * server and answers what it said; the page around it owns the address, the challenge and the remembered seat.
 */
export function GuestCall({ brand, title, link, join, challenge }: Readonly<{
  brand: string; title: string; link: LinkKind; join: (form: GuestForm | null) => Promise<DoorEvent>; challenge?: ReactNode;
}>) {
  const [event, setEvent] = useState<DoorEvent>({ kind: 'none' });
  const [form, setForm] = useState<GuestForm>({ name: '', email: '', phone: '' });
  const [busy, setBusy] = useState(false);
  const [room, setRoom] = useState<Readonly<{ micOn: boolean; camOn: boolean; micId?: string }> | null>(null);
  const [end, setEnd] = useState<EndKind | null>(null);

  const ask = useCallback(async () => {
    setBusy(true);
    try {
      setEvent(await join(link === 'general' ? form : null));
    } catch {
      setEvent({ kind: 'network' });
    } finally {
      setBusy(false);
    }
  }, [join, link, form]);
  const door = doorFor(link, event);
  // A token is good for a few minutes, and a device check may take longer: the room gets one of its own, for the same seat.
  const enter = async (choice: NonNullable<typeof room>) => { await ask(); setRoom(choice); };

  useEffect(() => {
    if (door.screen !== 'waiting' || busy) return;
    const again = setTimeout(() => void ask(), WAIT_AGAIN_MS);
    return () => clearTimeout(again);
  }, [door.screen, busy, ask]);

  // A seat may have been freed: coming back always asks the server again.
  const again = () => { setEnd(null); setRoom(null); if (link === 'general') setEvent({ kind: 'none' }); else void ask(); };
  if (end) return <EndScreen brand={brand} kind={end} onRetry={busy ? undefined : again} />;

  const answer = event.kind === 'answer' && event.status === 200 ? readJoinAnswer(event.body) : null;
  if (door.screen === 'ready' && answer?.state === 'joined') {
    const seat: LiveSeat = { serverUrl: answer.serverUrl, token: answer.token };
    return room
      ? <LiveRoom seat={seat} title={title} host={false} {...room} onClosed={setEnd} />
      : <DeviceCheck brand={brand} name={door.name} busy={busy} onJoin={(choice) => void enter(choice)} />;
  }
  switch (door.screen) {
    case 'waiting': return <WaitingScreen brand={brand} />;
    case 'unavailable': return <EndScreen brand={brand} kind="unavailable" />;
    case 'busy': return <EndScreen brand={brand} kind="busy" onRetry={() => void ask()} />;
    case 'offline': return <EndScreen brand={brand} kind="offline" onRetry={() => void ask()} />;
    default: return link === 'personal'
      ? <InviteStep brand={brand} title={title} busy={busy} onContinue={() => void ask()} />
      : <GuestFormStep brand={brand} title={title} form={form} onChange={setForm} challenge={challenge} busy={busy} onContinue={() => void ask()} />;
  }
}

/** The accepted device check on real devices; staff use it too. */
export function DeviceCheck({ brand, name, busy, onJoin }: Readonly<{
  brand: string; name: string | null; busy?: boolean; onJoin: (choice: Readonly<{ micOn: boolean; camOn: boolean; micId?: string }>) => void;
}>) {
  const devices = useDevices();
  return (
    <ReadyStep brand={brand} name={name} busy={busy} micOn={devices.micOn} camOn={devices.camOn} mics={devices.mics} micId={devices.micId}
      preview={devices.camera ? <TrackVideo track={devices.camera} mirror fit="cover" /> : undefined}
      onMic={devices.toggleMic} onCamera={devices.toggleCamera} onPickMic={devices.pickMic}
      onJoin={() => onJoin({ micOn: devices.micOn, camOn: devices.camOn, micId: devices.micId })} />
  );
}
