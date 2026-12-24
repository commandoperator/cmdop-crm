import type { LeadQueueSourceState } from '../packages/crm-ui/src';

export type LeadExample = {
  brand: string;
  workspace: string;
  project: string;
  queue: LeadQueueSourceState;
};

// Developer fixtures only. The host supplies scoped observations at runtime.
export function exampleQueue(key: string, title: string): LeadQueueSourceState {
  return {
    state: 'ready',
    observed_at: '2026-12-06T12:00:00Z',
    in_progress: { total: 0, remaining: 0, rows: [] },
    new: {
      total: 1,
      remaining: 0,
      rows: [{
        key,
        title,
        received_at: '2026-12-05',
        owner_present: false,
        next_step_present: false,
      }],
    },
    excluded: 0,
  };
}
