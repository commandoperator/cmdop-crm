/**
 * Today host read-only mapper. All facts, the applicable day and source
 * completeness come from the native obligations response, never Date.now().
 * No command, review, send, mutation or synthetic story data enters this host.
 */
import type { DeskCount, DeskFilter, DeskPerson, DeskRow } from '@reforms-crm/ui';
import {
  isDue, obligationCounts, orderObligations, queueFromRead,
  type ObligationsRead, type Obligation, type ObligationQueue,
} from '../../../../profiles/obligations.ts';
import { requireProfile } from './deployment.ts';

/** A profile id of this deployment (`@reforms-crm/deployment-profiles`), as CRM_WEB_PROFILE chose it. */
export type TodayProfile = string;

export type TodayFilter = DeskFilter;
export const todayFilters: readonly TodayFilter[] = ['today', 'reply', 'promised', 'followup', 'waiting'];
const unread = { state: 'unknown' } as const satisfies DeskCount;
export const unknownTodayCounts: Readonly<Record<TodayFilter, DeskCount>> = Object.freeze({
  today: unread, reply: unread, promised: unread, followup: unread, waiting: unread,
});

export function todayHostView(read: ObligationsRead, profile: TodayProfile, filter: TodayFilter) {
  const { words, linkedFirst: linked } = requireProfile(profile);
  if (!todayFilters.includes(filter)) throw new Error('Unknown Today filter');
  const queue = queueFromRead(read, words);
  const counts = obligationCounts(queue);
  const linkedFirst = (a: Obligation, b: Obligation) => Number(Boolean(b.dealId)) - Number(Boolean(a.dealId));
  const order = orderObligations(queue.items, linked ? linkedFirst : undefined);
  const items = order.filter(item => filter === 'today' ? isDue(item, queue.today) : item.kind === filter);
  const rows: DeskRow[] = items.map(item => ({
    id: item.id,
    name: item.name,
    // No guessed age or due date; exact server fact and profile text only.
    meta: item.dueOn ? `${item.title} · ${item.dueOn}` : `${item.title} · ${item.reason}`,
  }));
  const anyUnknown = queue.sources.some(source => source.coverage !== 'complete' || source.truncated);
  return {
    counts, rows, all: queue,
    notice: anyUnknown ? 'Some sources could not be fully read. Counts may be incomplete.' : null,
  };
}

/** We have no contact restriction read here: never claim outreach is allowed. */
export function todayPerson(queue: ObligationQueue, selectedId: string | null): DeskPerson | null {
  const item = queue.items.find(row => row.id === selectedId);
  if (!item || !item.contactId) return null;
  return {
    name: item.name,
    line: item.title,
    outreach: 'unknown',
    followUp: 'unknown',
    why: item.reason,
    tabs: {
      thread: { state: 'unavailable' },
      dossier: { state: 'unavailable' },
      deal: { state: 'unavailable' },
      timeline: { state: 'unavailable' },
    },
  };
}

export const todayLead = (profile: TodayProfile) => requireProfile(profile).todayLead;
