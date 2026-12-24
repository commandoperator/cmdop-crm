/**
 * The host's `read` for a page a deployment ships (`ConsumerPageProps.read`).
 *
 * The page names a path under its own consumer's routes (`…/ext/<consumer>/<path>`); the host owns everything else:
 * the address, the session, the gateway and the Sales grant fence (`guardedSalesRead`: workspace receipt and Sales
 * read grant before and after, so a grant withdrawn mid-read publishes nothing). 401/403 and changed access answer `denied`. Anything
 * else, including a path the host does not accept, answers `unavailable`.
 *
 * A deployment without declared reads (`DeploymentProfile.reads`) gets `notAdmittedRead`. The gateway checks each read
 * against the declared list and its pinned digest (`_lib/gateway/consumer-read-boundary.mjs`).
 */
import type { ConsumerRead, ConsumerReadResult } from '../../../../profiles/nav.ts';

export type ConsumerReadScope = Readonly<{ tenantId: string; projectId: string; principalId: string }>;
export type ConsumerReadGuard = <T>(scope: ConsumerReadScope, signal: AbortSignal,
  read: (options: { signal: AbortSignal }) => Promise<T>) => Promise<T>;
export type ConsumerGet = (url: string, options: { signal: AbortSignal }) => Promise<unknown>;

const CONSUMER = /^[a-z][a-z0-9-]{1,31}$/;
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
/** Relative, slash-terminated segments of a slug or uuid; no query, no dot segments, at most four deep. */
const PATH = /^(?:[a-z0-9][a-z0-9-]{0,63}\/){1,4}$/;

export const notAdmittedRead: ConsumerRead = async () => ({ status: 'unavailable' });

// These are the guard's explicit scope failures, including both post-read checks.
// Keep ordinary transport failures distinct so an outage does not look like revocation.
const invalidScope = new Set([
  'Sales read not permitted',
  'Sales viewer or workspace changed',
  'Sales grant changed during read',
  'Workspace grant changed during read',
]);

const statusOf = (error: unknown) =>
  error !== null && typeof error === 'object' && 'statusCode' in error ? (error as { statusCode: unknown }).statusCode : null;

/** The read a shipped page gets; `guard` and `get` are the host's own Sales fence and gateway transport. */
export function createConsumerRead({ consumer, scope, guard, get }: {
  consumer: string; scope: ConsumerReadScope; guard: ConsumerReadGuard; get: ConsumerGet;
}): ConsumerRead {
  if (!CONSUMER.test(consumer) || !UUID.test(scope.tenantId) || !UUID.test(scope.projectId) || !scope.principalId)
    return notAdmittedRead;
  const root = `/api/apix/crm/tenants/${scope.tenantId}/projects/${scope.projectId}/ext/${consumer}/`;
  return async (path: string, signal: AbortSignal): Promise<ConsumerReadResult> => {
    if (typeof path !== 'string' || !PATH.test(path)) return { status: 'unavailable' };
    try {
      const body = await guard(scope, signal, options => get(root + path, options));
      return signal.aborted ? { status: 'unavailable' } : { status: 'ok', body };
    } catch (error) {
      const status = statusOf(error);
      if (status === 401 || status === 403) return { status: 'denied' };
      if (error instanceof Error && invalidScope.has(error.message)) return { status: 'denied' };
      return { status: 'unavailable' };
    }
  };
}
