import { deploymentProfiles } from '@reforms-crm/deployment-profiles';

import type { DeploymentProfile } from '../../../../profiles/deployment.ts';

// Existing instances can supply just the base profile. Optional sections belong to the host contract.
export function findProfile(id: string | undefined): DeploymentProfile | undefined {
  return id && Object.hasOwn(deploymentProfiles, id) ? deploymentProfiles[id] : undefined;
}

export function requireProfile(id: string): DeploymentProfile {
  const profile = findProfile(id);
  if (!profile) throw new Error('Unsupported CRM profile');
  return profile;
}
