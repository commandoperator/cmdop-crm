'use client';

import { DeviceCheck, LiveRoom, type LiveSeat } from '@reforms-crm/call-room/live';
import { EndScreen, type EndKind } from '@reforms-crm/call-room';
import { Button } from '@djangocfg/ui-core/components';
import { useState } from 'react';

/** The staff's own call over the whole window: the device check, the room, and back to the list. Leaving does not end it for the guest. */
export function StaffCall({ brand, title, enter, onEnd, onCopyLink, onFreeSeat, onExit }: {
  brand: string; title: string; enter: () => Promise<LiveSeat | null>; onEnd: () => void; onCopyLink?: () => void; onFreeSeat?: () => void; onExit: () => void;
}) {
  const [room, setRoom] = useState<{ seat: LiveSeat; micOn: boolean; camOn: boolean; micId?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  // Asked for after the device check: a token is good for a few minutes.
  const join = async (choice: { micOn: boolean; camOn: boolean; micId?: string }) => {
    setBusy(true);
    const seat = await enter();
    if (seat) setRoom({ ...choice, seat });
    setBusy(false);
  };
  const [end, setEnd] = useState<EndKind | null>(null);
  return (
    <div className="fixed inset-0 z-40 overflow-y-auto bg-background" role="region" aria-label="Video call">
      {!room || end ? <Button variant="outline" className="fixed left-3 top-3 z-50" onClick={onExit}>Back to calls</Button> : null}
      {end ? <EndScreen brand={brand} kind={end} />
        : room ? <LiveRoom {...room} title={title} host onClosed={setEnd} onEnd={onEnd} onCopyLink={onCopyLink} onFreeSeat={onFreeSeat} />
          : <DeviceCheck brand={brand} name={null} busy={busy} onJoin={(choice) => void join(choice)} />}
    </div>
  );
}
