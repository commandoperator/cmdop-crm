"use client";

import { useCallback } from 'react';
import { readJoinAnswer, type DoorEvent } from '@reforms-crm/call-room';
import { GuestCall } from '@reforms-crm/call-room/live';

const key = (slug: string) => `crm.call.seat.${slug}`;

/** This browser's seat on a personal link, so that a reload is the same guest and not a second device. */
function remembered(slug: string): string | null {
  try { return window.localStorage.getItem(key(slug)); } catch { return null; }
}
function remember(slug: string, claim: string): void {
  try { window.localStorage.setItem(key(slug), claim); } catch { /* A reload then waits for the host. */ }
}

export function Guest({ brand, slug }: Readonly<{ brand: string; slug: string }>) {
  const join = useCallback(async (): Promise<DoorEvent> => {
    const claim = remembered(slug);
    const answer = await fetch(`/j/api/join/${slug}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(claim ? { claim } : {}), cache: 'no-store',
    });
    if (answer.status >= 500) return { kind: 'network' };
    const body: unknown = answer.status === 200 ? await answer.json() : null;
    const grant = readJoinAnswer(body);
    if (grant?.state === 'joined' && grant.claim) remember(slug, grant.claim);
    return { kind: 'answer', status: answer.status, body };
  }, [slug]);
  return <GuestCall brand={brand} title={`Call with ${brand}`} link="personal" join={join} />;
}
