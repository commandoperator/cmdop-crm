// Pure rules of the workspace scope: which endpoint a page asks, and what of the answer is kept.
import { isCrmUuid } from '../_lib/routes.ts';

export type WorkspaceOrganization = Readonly<{ tenantId: string; name: string }>;

/** The workspace endpoint for this page: the project's organization, or the person's organizations. */
export function workspacePath(projectId?: string | null) {
  return projectId ? (isCrmUuid(projectId) ? `/cfg/accounts/workspace/projects/${projectId}/` : null)
    : '/cfg/accounts/workspace/';
}

/** Keep only well-formed, distinct organizations from the server's answer, in its order. */
export function organizationsFrom(answer: unknown): WorkspaceOrganization[] {
  const list = (answer as { organizations?: unknown } | null)?.organizations;
  if (!Array.isArray(list)) return [];
  const seen = new Set<string>();
  return list.flatMap(item => {
    const tenantId = (item as WorkspaceOrganization)?.tenantId;
    const name = (item as WorkspaceOrganization)?.name;
    if (!isCrmUuid(tenantId) || typeof name !== 'string' || seen.has(tenantId)) return [];
    seen.add(tenantId);
    return [{ tenantId, name: name.slice(0, 120) }];
  });
}


/**
 * Does this web host serve the consumer Django runs? Django names its consumer in the workspace
 * answer (`consumer: {id, …}`), or null for a core-only deployment, where the web profile supplies words only. An
 * answer without the field comes from an older Django: nothing to compare. A named consumer must equal the
 * host's profile. A deployment that ships its own named consumer can require the field on every read.
 */
export function consumerAgrees(profile: string | null, answer: unknown, requireNamed = false): boolean {
  if (answer === null || typeof answer !== 'object' || !('consumer' in answer)) return !requireNamed;
  const consumer = (answer as { consumer: unknown }).consumer;
  if (consumer === null) return !requireNamed;
  const id = (consumer as { id?: unknown } | undefined)?.id;
  return typeof id === 'string' && profile !== null && id === profile;
}
