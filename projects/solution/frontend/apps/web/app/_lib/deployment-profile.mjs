import { deploymentProfiles } from '@reforms-crm/deployment-profiles';

/**
 * Is this the ID of a profile the deployment's own package ships? The gateway asks this instead of naming Core's
 * profiles, so an instance passes the same checks. It selects words and sections and grants nothing.
 */
export function isDeploymentProfile(id) {
  return typeof id === 'string' && Object.hasOwn(deploymentProfiles, id);
}
