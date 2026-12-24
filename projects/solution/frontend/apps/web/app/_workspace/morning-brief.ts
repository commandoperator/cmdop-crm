import type { BriefKey, BriefSection, MorningBriefState } from '@reforms-crm/ui';
import type { ObligationsRead, ObligationReadItem } from '../../../../profiles/obligations.ts';
import { stampConversations } from './mail-stamps.ts';
import { crmPaths, isCrmUuid } from '../_lib/routes.ts';

// Use only the part of Django's morning brief that the current workspace reads
// can represent. In particular an inbox sender is not a new lead or a held inquiry.
function unavailable(key: BriefKey, reason?: string): BriefSection {
  return { key, state: 'unavailable', reason };
}

function oldest(a: ObligationReadItem, b: ObligationReadItem) {
  return (a.dueOn ?? '9999-99-99').localeCompare(b.dueOn ?? '9999-99-99') || a.id.localeCompare(b.id);
}

export function morningBrief(read: ObligationsRead, summaries: ReadonlyMap<string, { subject?: string | null; latestMessageAt?: string }>,
  projectId: string, sales: boolean) {
  const links = new Map<string, string>();
  const mail = read.sources.find(source => source.id === 'mail');
  const deals = read.sources.find(source => source.id === 'deals');

  function section(key: 'replies' | 'waiting' | 'follow_ups_today' | 'gone_quiet'): BriefSection {
    const isMail = key === 'replies' || key === 'waiting';
    const kind = isMail ? key === 'replies' ? 'reply' : 'waiting' : 'followup';
    const source = isMail ? mail : sales ? deals : undefined;
    if (!source || source.coverage === 'unavailable' || !source.kinds.includes(kind)) return unavailable(key);
    const rows = read.items.filter(row => row.sourceId === source.id && row.kind === kind &&
      (isMail || (row.dueOn && (key === 'follow_ups_today' ? row.dueOn === read.today : row.dueOn < read.today))));
    const partial = source.truncated || source.coverage !== 'complete';
    if (!rows.length && partial) return unavailable(key, 'only part of the list could be checked.');
    const items = rows.sort(oldest).map(row => {
      if (isMail) {
        const id = row.id.slice('mail:'.length);
        const summary = row.id.startsWith('mail:') && isCrmUuid(id) ? summaries.get(id) : undefined;
        if (summary) links.set(row.id, crmPaths.mailThread(projectId, id, key === 'replies' ? 'reply' : 'waiting'));
        // The author of an outgoing message is the mailbox itself, not the client.
        const subject = summary ? summary.subject?.trim() || '(no subject)' : 'Subject unavailable';
        const sender = key === 'replies' && row.contactName;
        return { id: row.id, title: sender || subject, line: sender ? subject : undefined, time: row.dueOn ?? undefined };
      }
      if (isCrmUuid(row.dealId) && row.id === 'deals:' + row.dealId)
        links.set(row.id, crmPaths.salesDeal(projectId, row.dealId));
      return { id: row.id, title: row.dealName || 'Follow-up', line: row.contactName ?? undefined, time: row.dueOn ?? undefined };
    });
    const entries = isMail ? stampConversations(items, summaries,
      item => item.id.slice('mail:'.length), item => [item.title, item.line ?? '']) : items;
    return { key, state: 'ready', items: entries, truncated: partial };
  }

  const brief: MorningBriefState = {
    state: 'ready', day: read.today,
    sections: [
      unavailable('new_leads'), section('replies'), section('follow_ups_today'),
      unavailable('calls_today', 'no calendar is connected.'), unavailable('held'),
      section('gone_quiet'), section('waiting'), unavailable('review'),
    ],
  };
  return { brief, links };
}
