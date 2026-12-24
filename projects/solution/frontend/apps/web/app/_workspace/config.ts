import { productionBrand } from '@reforms-crm/deployment-profiles';

import { assistantAdmitted } from '../_lib/gateway/assistant-operations.mjs';
import { crmPaths, isCrmUuid } from '../_lib/routes.ts';
import { findProfile } from './deployment.ts';

// Sign-in is the app's own /auth page (AuthLayout from @djangocfg/layouts), as the Django-CFG layouts rule mounts it.
export const SIGN_IN_PATH = crmPaths.auth();

/** The deployment's profile named by CRM_WEB_PROFILE (the profiles come from the deployment's package). */
export function resolveWorkspace(profile: string | undefined) {
  const found = findProfile(profile);
  if (!found) return null;
  const { brand, themeKey, id } = found;
  return { brand, themeKey, profile: id, signInPath: SIGN_IN_PATH };
}

export function workspaceId(value: string | undefined) {
  return isCrmUuid(value) ? value : null;
}

// The deployment's entry-host brand; the consumer brands belong to their own hosts.
export const PRODUCTION_BRAND = productionBrand;

/**
 * Optional navigation modules this deployment has installed. Read once here, on the server; pages and the
 * sidebar never read the switches themselves. Sales (`CRM_WEB_SALES_HOST`) and Calls (`CRM_WEB_CALLS_HOST`, set by no
 * deployment until calls are switched on); later the Django capability read.
 */
export function installedModules(): readonly string[] {
  return [
    ...(process.env.CRM_WEB_MORNING_BRIEF === 'enabled' ? ['desk-brief'] : []),
    ...(process.env.CRM_WEB_SALES_HOST === 'enabled' ? ['sales'] : []),
    ...(process.env.CRM_WEB_CALLS_HOST === 'enabled' ? ['calls'] : []),
  ];
}

export function developmentWorkspace() {
  const host = resolveWorkspace(process.env.CRM_WEB_PROFILE);
  if (!host) return null;
  const brand = process.env.CRM_WEB_STAGE === 'production' ? PRODUCTION_BRAND : host.brand;
  const tenantId = workspaceId(process.env.CRM_WEB_TENANT_ID);
  // The organization whose assistant this deployment serves; null where the switch is off (CRM_WEB_ASSISTANT).
  // Without an organization of its own, a deployed stage finds the one of the opened project (useWorkspaceScope).
  const resolveScope = process.env.CRM_WEB_STAGE === 'rc' || process.env.CRM_WEB_STAGE === 'production';
  return { ...host, brand, tenantId, resolveScope, modules: installedModules(), assistant: assistantAdmitted() ? tenantId : null };
}

export type DeskSearch = { after?: string | string[] };

export function queueCursor(search: DeskSearch) {
  if (search.after === undefined) return undefined;
  return typeof search.after === 'string' ? workspaceId(search.after) : null;
}
