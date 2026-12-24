'use client';

import { useSession } from '@djangocfg/api/auth';
import { LeadQueue, type LeadQueueSourceState } from './lead-queue';
import {
  LeadQueueHost, leadReadOptions, pendingOrFailedRead,
  type LeadQueryObservation, type LeadQueryOptions, type LeadQueueReceipt, type LeadQueueScope,
} from './lead-queue-host';

type RevisionParams = { access_revision: string };

export type LeadQueueSessionClient = {
  getAccessQueryKey: (tenantId: string, projectId: string, viewId: string) => readonly unknown[];
  useAccess: (tenantId: string, projectId: string, viewId: string, options: LeadQueryOptions) => LeadQueryObservation<LeadQueueReceipt>;
  getQueueQueryKey: (tenantId: string, projectId: string, viewId: string, params: RevisionParams) => readonly unknown[];
  useQueue: (tenantId: string, projectId: string, viewId: string, params: RevisionParams, options: LeadQueryOptions) => LeadQueryObservation<LeadQueueSourceState>;
};

type Props = { scope: LeadQueueScope; client: LeadQueueSessionClient; example?: boolean };
const revisionPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-8[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function ScopedQueue({ scope, client, example, principal, sessionVersion, accessKey }: Props & {
  principal: string; sessionVersion: number; accessKey: readonly unknown[];
}) {
  const query = client.useAccess(scope.tenantId, scope.projectId, scope.viewId, leadReadOptions(accessKey));
  const blocked = pendingOrFailedRead(query);
  if (blocked) return <LeadQueue queue={blocked} example={example} onRetry={() => { void query.refetch(); }} />;

  const receipt = query.data;
  if (!receipt || receipt.viewerId !== principal || receipt.tenantId !== scope.tenantId
      || receipt.projectId !== scope.projectId || receipt.viewId !== scope.viewId
      || typeof receipt.accessRevision !== 'string' || receipt.accessRevision.length !== 36
      || !revisionPattern.test(receipt.accessRevision)) {
    return <LeadQueue queue={{ state: 'unavailable' }} example={example} onRetry={() => { void query.refetch(); }} />;
  }

  const params = { access_revision: receipt.accessRevision };
  return <LeadQueueHost access={receipt} example={example} client={{
    getQueryKey: (tenant, project, view) => [...client.getQueueQueryKey(tenant, project, view, params), sessionVersion],
    useQueue: (tenant, project, view, options) => client.useQueue(tenant, project, view, params, options),
  }} />;
}

// Kept internal to the package. Receive only the non-secret fields used for display and query isolation.
export function LeadQueueSessionView({ scope, client, example, session }: Props & {
  session: Pick<ReturnType<typeof useSession>, 'isAuthenticated' | 'principalId' | 'sessionVersion'>;
}) {
  if (!session.isAuthenticated) return <LeadQueue queue={{ state: 'signed_out' }} example={example} />;
  if (!session.principalId) return <LeadQueue queue={{ state: 'unavailable' }} example={example} />;

  // The browser principal partitions observers. The server verifies the grant on both reads.
  const accessKey = [...client.getAccessQueryKey(scope.tenantId, scope.projectId, scope.viewId),
    session.principalId, session.sessionVersion];
  return <ScopedQueue key={JSON.stringify(accessKey)} scope={scope} client={client} example={example}
    accessKey={accessKey} principal={session.principalId} sessionVersion={session.sessionVersion} />;
}

export function LeadQueueSessionHost(props: Props) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  return <LeadQueueSessionView {...props} session={{ isAuthenticated, principalId, sessionVersion }} />;
}
