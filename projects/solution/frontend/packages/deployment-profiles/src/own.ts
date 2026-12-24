/** An example deployment: change it, or ship your own `deployment-profiles` package (projects/instance). */

/** The brand production shows for this deployment's entry host. */
export const productionBrand = 'Example CRM';

/**
 * The deployment's public origin in production. The web refuses production unless CRM_WEB_PUBLIC_ORIGIN equals
 * it exactly, so a mistyped environment can never widen sign-in to another host. `https://<lowercase host>`, no path.
 */
export const productionOrigin = 'https://crm.localhost';

/**
 * Origins of this deployment's release-candidate stage: the public preview first, then private ones. Optional; without them no candidate
 * origin is admitted. Fixed here and never read from the environment.
 */
export const previewOrigins: readonly string[] = ['https://preview.example.com', 'https://candidate.example.com'];

/** The deployment's Django on its private backend network in production: `http://<container>:<port>`, no path. */
export const productionDjango = 'http://example-crm-django:8000';
