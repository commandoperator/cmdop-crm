/**
 * The deployment's profiles: what a CRM deployment calls things and which modules its sidebar shows.
 *
 * This package is the one frontend seam an instance replaces. The core's copy carries the SaaS and Realty profiles of
 * this repository; an instance lists `deployment-profiles` under `replaces` in crm-instance.json and ships its own
 * package with this name and this contract. The web host picks one profile by `CRM_WEB_PROFILE`; configuration only:
 * no profile grants anything or imports a module.
 */
import type { DeploymentProfile } from '../../../profiles/deployment.ts';
import type { ConsumerRead, ConsumerReadResult, NavModule, NavProfile } from '../../../profiles/nav.ts';
import type { ObligationWords } from '../../../profiles/obligations.ts';
import { realtyNav } from '../../../profiles/realty/nav.ts';
import { realtyWords } from '../../../profiles/realty/obligations.ts';
import { saasNav } from '../../../profiles/saas/nav.ts';
import { saasWords } from '../../../profiles/saas/obligations.ts';

export type { ConsumerRead, ConsumerReadResult, NavModule, NavProfile, ObligationWords };

export type { ConsumerPage, ConsumerPageProps, ConsumerReadOperation, ConsumerReads, DeploymentProfile } from '../../../profiles/deployment.ts';

export { previewOrigins, productionBrand, productionDjango, productionOrigin } from './own.ts';

export const deploymentProfiles: Readonly<Record<string, DeploymentProfile>> = Object.freeze({
  saas: Object.freeze({
    id: 'saas', brand: 'SaaS CRM', themeKey: 'reforms-crm-saas-theme', nav: saasNav, words: saasWords,
    todayLead: 'What I owe · Project team', linkedFirst: false,
  }),
  realty: Object.freeze({
    id: 'realty', brand: 'Realty CRM', themeKey: 'reforms-crm-realty-theme', nav: realtyNav, words: realtyWords,
    todayLead: 'What I owe · Realty advisor', linkedFirst: true,
  }),
});
