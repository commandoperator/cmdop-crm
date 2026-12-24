import type { ObligationExample } from '../obligations';

// Neutral profile: every source checked and nothing owed — a known zero.
export const coreObligations: ObligationExample = {
  brand: 'CRM',
  workspace: 'Development workspace',
  project: 'Example project',
  view: 'What I owe',
  queue: {
    today: '2026-12-08',
    sources: [
      { id: 'mail', label: 'Mail', kinds: ['reply', 'waiting'], coverage: 'complete' },
      { id: 'tasks', label: 'Tasks', kinds: ['promised', 'followup', 'waiting'], coverage: 'complete' },
    ],
    items: [],
  },
  restrictions: {},
};
