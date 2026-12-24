import { Button } from '@djangocfg/ui-core/components';
import { DoorFrame } from './door-frame';

export type EndKind = 'left' | 'ended' | 'unavailable' | 'busy' | 'offline';

const words: Record<EndKind, { title: string; line: string }> = {
  left: { title: 'You left the call', line: 'You can join again with the same link while the call is on.' },
  ended: { title: 'The call has ended', line: 'Thank you for joining.' },
  // Every refusal reads the same: the page never says why a link failed (closed, expired, unknown, full).
  unavailable: { title: 'This link cannot be used', line: 'The call may have ended or the link may have expired. Ask the person who sent it for a new one.' },
  busy: { title: 'Too many attempts', line: 'Wait a minute and try again.' },
  offline: { title: 'No connection', line: 'Check your internet connection and try again.' },
};

/** Where a guest ends up outside the room. `onRetry` is drawn where trying again can help. */
export function EndScreen({ brand, kind, onRetry }: Readonly<{ brand: string; kind: EndKind; onRetry?: () => void }>) {
  const { title, line } = words[kind];
  const retry = kind === 'left' ? 'Join again' : 'Try again';
  return (
    <DoorFrame brand={brand}>
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      <p className="text-muted-foreground">{line}</p>
      {onRetry && (kind === 'left' || kind === 'busy' || kind === 'offline') ? <Button size="lg" className="mt-2 w-full" onClick={onRetry}>{retry}</Button> : null}
    </DoorFrame>
  );
}

/**
 * A personal link already open on another device (server answer `waiting`). The host can free it (
 * `release-seat`); the binding then joins from here by itself.
 */
export function WaitingScreen({ brand }: Readonly<{ brand: string }>) {
  return (
    <DoorFrame brand={brand}>
      <h1 className="text-2xl font-semibold tracking-tight">This invitation is open on another device</h1>
      <p className="text-muted-foreground">Join from that device, or keep this page open: when the host frees the invitation, you join from here.</p>
      <p role="status" className="text-sm text-muted-foreground">Waiting for the host…</p>
    </DoorFrame>
  );
}
