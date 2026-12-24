export const teamADesk = {
  brand: 'SaaS CRM',
  workspace: 'Software projects',
  project: 'Team A',
  view: 'Staff follow-up',
  inquiry: 'Vehicle data API pricing inquiry',
  contextLabel: 'Source handoff',
  context: 'Developer portal referral · Fleet API pricing',
  entry: {
    tenantId: 'example-saas',
    projectId: 'example-team-a',
    viewerId: 'example-staff',
    accessRevision: 'team-a-access-1',
    viewId: 'staff-follow-up',
    sourceId: 'example-team-a-01',
    draftRevisionId: 'example-team-a-reply-2',
  },
  draft: 'Would a sample Fleet API quote for 120 vehicles help with your evaluation?',
  contact: { id: 'example-fleet-contact', name: 'Robin Vale' },
  history: {
    state: 'ready',
    messages: [
      'Robin asked whether one API key can cover 120 vehicles.',
      'The integrations desk referred the pricing question to sales.',
    ],
  },
} as const;
