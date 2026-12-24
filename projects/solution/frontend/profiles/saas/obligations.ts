import type { ObligationExample, ObligationWords } from '../obligations';

const saasSources: Readonly<Record<string, string>> = { mail: 'Project mail', deals: 'Deals', tasks: 'Staff follow-ups' };

/** SaaS words for the native read: staff follow-up on software projects. */
export const saasWords: ObligationWords = {
  source: id => saasSources[id] ?? id,
  name: item => item.contactName ?? (item.kind === 'reply' ? 'Unlinked inquiry' : item.dealName ?? 'Deal'),
  title: item => (item.kind === 'reply' ? 'Inquiry' : item.dealName ?? 'Deal'),
  reason: (item, today) => {
    if (item.kind === 'reply') return 'An inquiry is waiting for a reply.';
    if (item.dueOn === null) return 'No follow-up date is set.';
    return item.dueOn <= today ? 'The follow-up date on the deal has come.' : 'A follow-up is planned on the deal.';
  },
};

// Synthetic staff follow-up for two software projects. The SaaS source has no follow-up restriction field,
// so that fact is unknown rather than clear.
export const teamAObligations: ObligationExample = {
  brand: 'SaaS CRM',
  workspace: 'Software projects',
  project: 'Team A',
  view: 'Staff follow-up',
  queue: {
    today: '2026-12-08',
    sources: [
      { id: 'mail', label: 'Project mail', kinds: ['reply', 'waiting'], coverage: 'complete' },
      { id: 'notes', label: 'Staff follow-ups', kinds: ['promised', 'followup'], coverage: 'complete' },
    ],
    items: [
      {
        id: 'saas-reply-1', kind: 'reply', sourceId: 'mail', name: 'Robin Vale', contactId: 'example-fleet-contact', dealId: null,
        title: 'Vehicle data API pricing inquiry', reason: 'The integrations desk referred a pricing question to sales.',
        dueOn: '2026-12-08', evidence: { kind: 'record', revision: 'saas-mail-3' },
      },
      {
        id: 'saas-promised-1', kind: 'promised', sourceId: 'notes', name: 'Robin Vale', contactId: 'example-fleet-contact', dealId: null,
        title: 'Send a sample quote for 120 vehicles', reason: 'A staff follow-up recorded on the inquiry.',
        dueOn: '2026-12-10', evidence: { kind: 'record', revision: 'saas-note-1' },
      },
      {
        id: 'saas-waiting-1', kind: 'waiting', sourceId: 'mail', name: 'Avery Stone', contactId: 'example-saas-avery', dealId: null,
        title: 'Onboarding questions', reason: 'A reply to Avery was observed in project mail.',
        dueOn: null, evidence: { kind: 'outbound_observed', observedAt: '2026-12-07T15:20:00Z' },
      },
    ],
  },
  restrictions: {
    'example-fleet-contact': { doNotContact: { state: 'clear' }, doNotFollowUp: { state: 'unknown' } },
    'example-saas-avery': { doNotContact: { state: 'clear' }, doNotFollowUp: { state: 'unknown' } },
  },
};
