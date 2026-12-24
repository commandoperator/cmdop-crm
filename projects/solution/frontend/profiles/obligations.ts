/**
 * Development contract for the operator's "what I owe" queue and the client block's restrictions.
 * Core reads no clock and imports neither consumer: the host or profile supplies `today`,
 * ordering policy and optional sections. Nothing here writes.
 */

export type ObligationKind = 'reply' | 'promised' | 'followup' | 'waiting';
export const obligationKinds: readonly ObligationKind[] = ['reply', 'followup', 'promised', 'waiting'];

/** A calendar day `YYYY-MM-DD` in the profile's applicable time. */
export type CalendarDay = string;

export type SourceCoverage = 'complete' | 'incomplete' | 'unavailable';

export type ObligationSource = Readonly<{
  id: string;
  label: string;
  kinds: readonly ObligationKind[];
  coverage: SourceCoverage;
  /** Set when the source returned only part of its rows (a cap, a filter or undated rows). */
  truncated?: boolean;
}>;

export type ObligationEvidence =
  | { kind: 'record'; revision: string }
  /** An outbound message was observed. It is never a delivery receipt. */
  | { kind: 'outbound_observed'; observedAt: string };

export type Obligation = Readonly<{
  id: string;
  kind: ObligationKind;
  sourceId: string;
  /** Who or what the item is about; either link may be absent. */
  name: string;
  contactId: string | null;
  dealId: string | null;
  title: string;
  reason: string;
  dueOn: CalendarDay | null;
  evidence: ObligationEvidence;
}>;

export type ObligationQueue = Readonly<{
  today: CalendarDay;
  sources: readonly ObligationSource[];
  items: readonly Obligation[];
}>;

export type CountValue =
  | { state: 'known'; value: number }
  | { state: 'at_least'; value: number }
  | { state: 'unknown' };

const day = /^\d{4}-\d{2}-\d{2}$/;

/** "Today" is a roll-up over the kinds that can be due, never a fifth kind. */
export const dueKinds: readonly ObligationKind[] = ['reply', 'promised', 'followup'];

export function isDue(item: Obligation, today: CalendarDay) {
  if (!day.test(today)) throw new Error('today must be a calendar day');
  return dueKinds.includes(item.kind) && item.dueOn !== null && day.test(item.dueOn) && item.dueOn <= today;
}

function count(queue: ObligationQueue, kinds: readonly ObligationKind[], match: (item: Obligation) => boolean): CountValue {
  const feeding = queue.sources.filter(source => source.kinds.some(kind => kinds.includes(kind)));
  const value = queue.items.filter(item => kinds.includes(item.kind) && match(item)).length;
  // No source declared for these kinds: nothing was checked, so the count is unknown.
  if (feeding.length === 0) return { state: 'unknown' };
  const partial = feeding.some(source => source.coverage !== 'complete' || source.truncated);
  if (!partial) return { state: 'known', value };
  return value > 0 ? { state: 'at_least', value } : { state: 'unknown' };
}

export function obligationCounts(queue: ObligationQueue): Record<ObligationKind | 'today', CountValue> {
  for (const item of queue.items) {
    if (!queue.sources.some(source => source.id === item.sourceId && source.kinds.includes(item.kind))) {
      throw new Error(`item ${item.id} has no source declaring its kind`);
    }
  }
  return {
    today: count(queue, dueKinds, item => isDue(item, queue.today)),
    reply: count(queue, ['reply'], () => true),
    followup: count(queue, ['followup'], () => true),
    promised: count(queue, ['promised'], () => true),
    waiting: count(queue, ['waiting'], () => true),
  };
}

export type ObligationOrder = (a: Obligation, b: Obligation) => number;

/** Core order: kind, then earliest due day (undated last), then id. A profile may refine within a kind. */
export function orderObligations(items: readonly Obligation[], refine?: ObligationOrder): Obligation[] {
  const rank = (kind: ObligationKind) => obligationKinds.indexOf(kind);
  return [...items].sort((a, b) =>
    rank(a.kind) - rank(b.kind)
    || (refine ? refine(a, b) : 0)
    || (a.dueOn ?? '9999-99-99').localeCompare(b.dueOn ?? '9999-99-99')
    || a.id.localeCompare(b.id));
}

/** The native obligations read (`Obligations` in the generated client), structurally: facts, no words. */
export type ObligationReadItem = Readonly<{
  id: string;
  kind: ObligationKind;
  sourceId: string;
  contactId: string | null;
  contactName: string | null;
  dealId: string | null;
  dealName: string | null;
  dueOn: CalendarDay | null;
  revision: string;
}>;

export type ObligationsRead = Readonly<{
  today: CalendarDay;
  sources: readonly Readonly<{ id: string; kinds: readonly ObligationKind[]; coverage: SourceCoverage; truncated: boolean }>[];
  items: readonly ObligationReadItem[];
}>;

/** The profile's words for a read. Core writes no copy of its own. */
export type ObligationWords = Readonly<{
  source: (id: string) => string;
  name: (item: ObligationReadItem) => string;
  title: (item: ObligationReadItem) => string;
  reason: (item: ObligationReadItem, today: CalendarDay) => string;
}>;

/** The queue Core counts and orders, from the native read and the profile's words. */
export function queueFromRead(read: ObligationsRead, words: ObligationWords): ObligationQueue {
  if (!day.test(read.today)) throw new Error('today must be a calendar day');
  return {
    today: read.today,
    sources: read.sources.map(source => ({
      id: source.id, label: words.source(source.id), kinds: source.kinds, coverage: source.coverage,
      ...(source.truncated ? { truncated: true } : {}),
    })),
    items: read.items.map(item => ({
      id: item.id, kind: item.kind, sourceId: item.sourceId, name: words.name(item), contactId: item.contactId,
      dealId: item.dealId, title: words.title(item), reason: words.reason(item, read.today), dueOn: item.dueOn,
      evidence: { kind: 'record', revision: item.revision },
    })),
  };
}

/** One restriction as read from the record. Unknown is never treated as permitted. */
export type Restriction =
  | { state: 'set'; reason: string | null }
  | { state: 'clear' }
  | { state: 'unknown' };

export type Restrictions = Readonly<{ doNotContact: Restriction; doNotFollowUp: Restriction }>;

export type Gate = 'allowed' | 'blocked' | 'unknown';

/** The native restrictions read (`ContactRestrictions` in the generated client), structurally. */
export type RestrictionsRead = Readonly<{
  contactId: string;
  doNotContact: Readonly<{ state: string }>;
  doNotFollowUp: Readonly<{ state: string }>;
}>;

function restrictionFrom(fact: Readonly<{ state: string }> | undefined): Restriction {
  // The native read carries no reason; a value this contract does not know reads as unknown, never as clear.
  if (fact?.state === 'set') return { state: 'set', reason: null };
  if (fact?.state === 'clear') return { state: 'clear' };
  return { state: 'unknown' };
}

/** Core restrictions from the native read. No read (failed, or another contact's) is unknown on both facts. */
export function restrictionsFromRead(read: RestrictionsRead | null | undefined, contactId: string): Restrictions {
  if (!read || read.contactId !== contactId) return { doNotContact: { state: 'unknown' }, doNotFollowUp: { state: 'unknown' } };
  return { doNotContact: restrictionFrom(read.doNotContact), doNotFollowUp: restrictionFrom(read.doNotFollowUp) };
}

function gate(...facts: Restriction[]): Gate {
  if (facts.some(fact => fact.state === 'set')) return 'blocked';
  if (facts.some(fact => fact.state === 'unknown')) return 'unknown';
  return 'allowed';
}

/** Outreach checks do-not-contact; a follow-up checks both. */
export function restrictionGate(restrictions: Restrictions): { outreach: Gate; followUp: Gate } {
  return {
    outreach: gate(restrictions.doNotContact),
    followUp: gate(restrictions.doNotContact, restrictions.doNotFollowUp),
  };
}

/** A client-block section a profile may add. Non-native sections say where their facts come from. */
export type DossierSection = Readonly<{
  id: string;
  label: string;
  provenance: 'native' | 'profile_source';
  state: 'ready' | 'incomplete' | 'unavailable';
  facts: readonly (readonly [label: string, value: string])[];
}>;

export type ObligationExample = Readonly<{
  brand: string;
  workspace: string;
  project: string;
  view: string;
  queue: ObligationQueue;
  restrictions: Readonly<Record<string, Restrictions>>;
  sections?: Readonly<Record<string, readonly DossierSection[]>>;
  order?: ObligationOrder;
}>;
