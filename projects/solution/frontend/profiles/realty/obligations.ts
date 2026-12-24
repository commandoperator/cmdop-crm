import type { Obligation, ObligationExample, ObligationWords } from '../obligations';

const realtySources: Readonly<Record<string, string>> = { mail: 'Advisor mail', deals: 'Opportunities', tasks: 'Tasks' };

/** Realty words for the native read: an advisor's desk, opportunities rather than deals. */
export const realtyWords: ObligationWords = {
  source: id => realtySources[id] ?? id,
  name: item => item.contactName ?? (item.kind === 'reply' ? 'Unlinked inquiry' : item.dealName ?? 'Opportunity'),
  title: item => (item.kind === 'reply' ? 'Inquiry' : item.dealName ?? 'Opportunity'),
  reason: (item, today) => {
    if (item.kind === 'reply') return 'An inquiry is waiting for a reply.';
    if (item.dueOn === null) return 'No follow-up date is set.';
    if (item.dueOn < today) return 'The follow-up date set on the opportunity has passed.';
    return item.dueOn === today ? 'The follow-up on the opportunity is due today.' : 'A follow-up is planned on the opportunity.';
  },
};

// The Realty profile puts items linked to an opportunity first within a kind.
const linkedFirst = (a: Obligation, b: Obligation) => Number(Boolean(b.dealId)) - Number(Boolean(a.dealId));

// Synthetic advisor desk. Cadence and scoring rules stay in the Realty consumer; only their results appear here.
export const realtyObligations: ObligationExample = {
  brand: 'Realty CRM',
  workspace: 'Real estate desk',
  project: 'Harbor Realty',
  view: 'Advisor follow-up',
  order: linkedFirst,
  queue: {
    today: '2026-12-08',
    sources: [
      { id: 'mail', label: 'Advisor mail', kinds: ['reply', 'waiting'], coverage: 'complete' },
      { id: 'tasks', label: 'Tasks', kinds: ['promised', 'waiting'], coverage: 'complete' },
      { id: 'deals', label: 'Opportunities', kinds: ['followup'], coverage: 'complete' },
    ],
    items: [
      {
        id: 'realty-reply-1', kind: 'reply', sourceId: 'mail', name: 'Ellis Park', contactId: 'example-buyer-contact', dealId: 'example-harbor-court',
        title: 'Buyer viewing inquiry', reason: 'Ellis asked about a Saturday viewing at Harbor Court.',
        dueOn: '2026-12-08', evidence: { kind: 'record', revision: 'realty-mail-4' },
      },
      {
        id: 'realty-followup-1', kind: 'followup', sourceId: 'deals', name: 'Jordan Blake', contactId: 'example-seller-contact', dealId: 'example-river-loft',
        title: 'River Loft listing', reason: 'The follow-up date set on the opportunity has passed.',
        dueOn: '2026-12-06', evidence: { kind: 'record', revision: 'realty-deal-9' },
      },
      {
        id: 'realty-promised-1', kind: 'promised', sourceId: 'tasks', name: 'Ellis Park', contactId: 'example-buyer-contact', dealId: 'example-harbor-court',
        title: 'Send the Harbor Court floor plan', reason: 'A task due today.',
        dueOn: '2026-12-08', evidence: { kind: 'record', revision: 'realty-task-2' },
      },
      {
        id: 'realty-promised-2', kind: 'promised', sourceId: 'tasks', name: 'Office', contactId: null, dealId: null,
        title: 'Renew the listing photos licence', reason: 'A task due in three days.',
        dueOn: '2026-12-11', evidence: { kind: 'record', revision: 'realty-task-5' },
      },
      {
        id: 'realty-waiting-1', kind: 'waiting', sourceId: 'tasks', name: 'Quinn Harper', contactId: 'example-quinn', dealId: null,
        title: 'Signed viewing consent', reason: 'A task marked waiting.',
        dueOn: null, evidence: { kind: 'record', revision: 'realty-task-7' },
      },
    ],
  },
  restrictions: {
    'example-buyer-contact': { doNotContact: { state: 'clear' }, doNotFollowUp: { state: 'clear' } },
    'example-seller-contact': { doNotContact: { state: 'clear' }, doNotFollowUp: { state: 'set', reason: 'Asked to pause follow-ups' } },
    'example-quinn': { doNotContact: { state: 'set', reason: null }, doNotFollowUp: { state: 'clear' } },
  },
  sections: {
    'example-buyer-contact': [{
      id: 'score', label: 'Lead score', provenance: 'profile_source', state: 'ready',
      facts: [['Score', '72'], ['Reason', 'Asked for a second viewing']],
    }],
  },
};
