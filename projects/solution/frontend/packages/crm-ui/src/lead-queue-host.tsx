'use client';

import { LeadQueue, type LeadQueueSourceState, type LeadQueueState } from './lead-queue';

export type LeadQueueScope = {
  tenantId: string;
  projectId: string;
  viewId: string;
};

export type LeadQueueReceipt = LeadQueueScope & {
  viewerId: string;
  accessRevision: string;
};

export type LeadQueueAccess = LeadQueueReceipt | 'signed_out' | 'denied';

export type LeadQueryOptions = {
  query: {
    queryKey: readonly unknown[];
    gcTime: number;
    staleTime: number;
    refetchOnMount: 'always';
    retry: false;
    placeholderData: () => undefined;
  };
  request: { expectedStatus: 200; validation: 'strict'; cache: 'no-store' };
};

export type LeadQueryObservation<T> = {
  status: 'pending' | 'error' | 'success';
  fetchStatus: 'fetching' | 'paused' | 'idle';
  isFetchedAfterMount: boolean;
  isPlaceholderData: boolean;
  data: T | undefined;
  error: unknown;
  refetch: () => Promise<unknown>;
};

// The admitted host supplies the generated operation's key builder and query hook.
export type LeadQueueClient = {
  getQueryKey: (tenantId: string, projectId: string, viewId: string) => readonly unknown[];
  useQueue: (tenantId: string, projectId: string, viewId: string, options: LeadQueryOptions) => LeadQueryObservation<LeadQueueSourceState>;
};

export function leadReadOptions(queryKey: readonly unknown[]): LeadQueryOptions {
  return {
    query: { queryKey, gcTime: 0, staleTime: 0, refetchOnMount: 'always', retry: false, placeholderData: () => undefined },
    request: { expectedStatus: 200, validation: 'strict', cache: 'no-store' },
  };
}

export function pendingOrFailedRead(query: LeadQueryObservation<unknown>): LeadQueueState | undefined {
  if (query.fetchStatus === 'paused') return { state: 'unavailable' };
  if (query.fetchStatus === 'fetching' || query.isPlaceholderData || !query.isFetchedAfterMount || query.status === 'pending') {
    return { state: 'loading' };
  }
  if (query.status === 'error') {
    const error = query.error;
    if (error instanceof Error && error.name === 'APIError' && 'statusCode' in error) {
      if (error.statusCode === 401) return { state: 'signed_out' };
      if (error.statusCode === 403) return { state: 'denied' };
    }
    return { state: 'unavailable' };
  }
}

type HostProps = { access: LeadQueueAccess; client: LeadQueueClient; example?: boolean };

function AuthorizedQueue({ scope, client, queryKey, example }: {
  scope: LeadQueueReceipt; client: LeadQueueClient; queryKey: readonly unknown[]; example?: boolean;
}) {
  const query = client.useQueue(scope.tenantId, scope.projectId, scope.viewId, leadReadOptions(queryKey));
  const state = pendingOrFailedRead(query) ?? query.data ?? { state: 'unavailable' };
  return <LeadQueue queue={state} example={example} onRetry={() => { void query.refetch(); }} />;
}

export function LeadQueueHost({ access, client, example }: HostProps) {
  if (typeof access === 'string') return <LeadQueue queue={{ state: access }} example={example} />;
  const operationKey = client.getQueryKey(access.tenantId, access.projectId, access.viewId);
  const queryKey = [...operationKey, access.viewerId, access.accessRevision];
  return <AuthorizedQueue key={JSON.stringify(queryKey)} scope={access} client={client} queryKey={queryKey} example={example} />;
}
