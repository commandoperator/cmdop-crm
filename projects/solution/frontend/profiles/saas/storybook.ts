import { exampleQueue, type LeadExample } from '../lead-example';

export const teamAStaff: LeadExample = {
  brand: 'SaaS CRM',
  workspace: 'Software projects',
  project: 'Team A',
  queue: exampleQueue('example-team-a-01', 'Vehicle data API pricing inquiry'),
};

export const teamBStaff: LeadExample = {
  brand: 'SaaS CRM',
  workspace: 'Software projects',
  project: 'Team B',
  queue: exampleQueue('example-team-b-01', 'Build agent onboarding inquiry'),
};
