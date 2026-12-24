/**
 * Read-only Today → Sales Deal association. No endpoint or write grant.
 * An obligations follow-up is NOT proof that the current actor can read its
 * Deal: the host must additionally pass a fresh Django Sales read grant fence.
 */
import type { ObligationsRead } from '../../../../profiles/obligations.ts';
import type { DealDetail } from '../_lib/api/generated/models/dealDetail.zod';
import { crmPaths, isCrmUuid } from '../_lib/routes.ts';

export type TodayDealCandidate = Readonly<{
  obligationId: string;
  dealId: string;
  contactId: string;
  dueOn: string;
  revision: string;
}>;

/** Refuse undated, unlinked, malformed or non-deal items. */
export function todayDealCandidate(read: ObligationsRead, selectedId: string | null): TodayDealCandidate | null {
  if (!selectedId || !read || !Array.isArray(read.items)) return null;
  const row = read.items.find(x => x.id === selectedId);
  if (!row || row.kind !== 'followup' || row.sourceId !== 'deals' ||
      !row.dealId || !isCrmUuid(row.dealId) || !row.contactId || !isCrmUuid(row.contactId) ||
      row.id !== `deals:${row.dealId}` || !row.dueOn ||
      !/^\d{4}-\d{2}-\d{2}$/.test(row.dueOn) || !/^[1-9][0-9]{0,15}$/.test(row.revision)) return null;
  return { obligationId: row.id, dealId: row.dealId, contactId: row.contactId,
    dueOn: row.dueOn, revision: row.revision };
}

/**
 * Only show the tab if the Sales record still describes the SAME open follow-up
 * revision, day and linked client. Any changed/stale association stays unavailable.
 */
export function currentTodayDeal(candidate: TodayDealCandidate, detail: DealDetail): boolean {
  return detail?.deal?.id === candidate.dealId &&
    detail.deal.version.toString() === candidate.revision &&
    detail.deal.nextFollowUpOn === candidate.dueOn && detail.outcome === 'open' &&
    detail.participants.some(person => person.contactId === candidate.contactId && person.role === 'client');
}

/** Only a canonical same-project relative route; never trust a supplied URL. */
export function todayDealHref(projectId: string, dealId: string): string | null {
  if (!isCrmUuid(projectId) || !isCrmUuid(dealId)) return null;
  return crmPaths.salesDeal(projectId, dealId);
}
