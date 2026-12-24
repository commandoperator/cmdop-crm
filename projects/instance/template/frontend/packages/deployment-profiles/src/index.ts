/**
 * {{name}}'s deployment profiles: this package replaces the core's `@reforms-crm/deployment-profiles` (crm-instance.json
 * `replaces`). Same name, same contract; the core's web app type-checks against it. Optional sections use the same contract.
 */
import type { NavProfile } from '../../../../core/projects/solution/frontend/profiles/nav.ts';
import type { ObligationWords } from '../../../../core/projects/solution/frontend/profiles/obligations.ts';
import type { DeploymentProfile as HostProfile } from '../../../../core/projects/solution/frontend/profiles/deployment.ts';

export type { NavProfile, ObligationWords };

export type DeploymentProfile = HostProfile & Readonly<{ requireNamedConsumer: boolean }>;

export const productionBrand = '{{name}} CRM';

/** Must match crm-instance.json `deploy.host` and `deploy.django_service` (make crm-core-check). */
export const productionOrigin = 'https://crm.{{network_name}}.invalid';
export const productionDjango = 'http://{{network_name}}-crm-django:8000';

const sources: Readonly<Record<string, string>> = { mail: 'Mail', deals: 'Deals', tasks: 'Tasks' };

const words: ObligationWords = {
  source: id => sources[id] ?? id,
  name: item => item.contactName ?? (item.kind === 'reply' ? 'Unlinked inquiry' : item.dealName ?? 'Deal'),
  title: item => (item.kind === 'reply' ? 'Inquiry' : item.dealName ?? 'Deal'),
  reason: (item, today) => {
    if (item.kind === 'reply') return 'An inquiry is waiting for a reply.';
    if (item.dueOn === null) return 'No follow-up date is set.';
    return item.dueOn <= today ? 'The follow-up date has come.' : 'A follow-up is planned.';
  },
};

export const deploymentProfiles: Readonly<Record<string, DeploymentProfile>> = Object.freeze({
  '{{consumer_id}}': Object.freeze({
    id: '{{consumer_id}}', brand: '{{name}} CRM', themeKey: '{{name}}-crm-theme', nav: { modules: ['core', 'sales'] }, words,
    requireNamedConsumer: true,
    todayLead: 'What I owe', linkedFirst: false,
  }),
});
