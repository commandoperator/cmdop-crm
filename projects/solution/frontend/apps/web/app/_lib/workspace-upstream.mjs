import { productionDjango } from '@reforms-crm/deployment-profiles';

// The deployment's own Django in production (from @reforms-crm/deployment-profiles, CRM-only backend alias).
const privateDjango = /^http:\/\/[a-z][a-z0-9-]{0,62}:[1-9][0-9]{1,4}$/;

export function djangoOrigin() {
  if (process.env.CRM_WEB_STAGE !== 'production') return 'http://django:8000';
  if (!privateDjango.test(productionDjango)) throw new Error('The deployment names no private Django origin.');
  return productionDjango;
}
