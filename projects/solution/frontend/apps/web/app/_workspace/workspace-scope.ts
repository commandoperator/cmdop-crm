'use client';

// Which organization (tenant) a signed-in page reads. Fixture stages pass their configured tenant; preview and production ask
// the server and accept the answer only for the same account and session epoch. A project page asks for its project's
// organization (`/cfg/accounts/workspace/projects/<id>/`), so a person in two organizations
// opens each project under its own tenant; the project list asks for the list (`/cfg/accounts/workspace/`).
import { djangoFetch } from '@djangocfg/api';
import { useSession } from '@djangocfg/api/auth';
import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { clearDeniedDeskAccess, clearDeskProjectPages, deskProjectPagesSettled, renewDeskProjectPages } from '../_lib/gateway/desk-query-cache.mjs';
import { clearDeniedDirectoryAccess } from '../_lib/gateway/directory-query-cache.mjs';
import { isCrmUuid } from '../_lib/routes';

import { consumerAgrees, organizationsFrom, workspacePath, type WorkspaceOrganization } from './workspace-organizations.ts';
import { accessRefused } from './access-refused';
import { refreshOnReturn } from './refresh-on-return';
import { useWorkspaceProfile } from './workspace-host';
import { useReportNavCounts } from './workspace-nav';
import { findProfile } from './deployment';

export type { WorkspaceOrganization };
type Answer = { tenantId: string | null; viewerId: string; organizations?: WorkspaceOrganization[] };

/** The same person, session and page, answered before: it stays while it is asked again. The project list drops its answer itself when it may not stay. */
function keeps(known: { request: Asked; tenantId: string | null; organizations: readonly unknown[]; failed?: boolean }, next: Asked) {
  return (known.tenantId !== null || known.organizations.length > 0) && !known.failed
    && known.request.path === next.path && known.request.principalId === next.principalId
    && known.request.sessionVersion === next.sessionVersion && known.request.profile === next.profile;
}
type Asked = { path: string; principalId: string; sessionVersion: number; profile: string | null | undefined };

export function useWorkspaceScope(fixedTenantId: string | null, resolveScope: boolean, projectId?: string | null) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const profile = useWorkspaceProfile();
  const client = useQueryClient();
  const reportCounts = useReportNavCounts();
  const path = workspacePath(projectId);
  const [visit, setVisit] = useState(0);
  // The same address can be opened twice with another lookup in between. Each visit needs its own answer.
  const request = useMemo(() => {
    if (fixedTenantId || !isAuthenticated || !principalId || !resolveScope || !path) return null;
    return { path, principalId, sessionVersion, profile, visit };
  }, [fixedTenantId, isAuthenticated, principalId, resolveScope, path, sessionVersion, profile, visit]);
  const [scope, setScope] = useState<{
    request: NonNullable<typeof request>; tenantId: string | null; organizations: WorkspaceOrganization[];
    failed?: boolean;
    denied?: boolean;
  } | null>(null);
  // Asked for by a person after a refusal or a failure: nothing earlier stays on the project list.
  const retry = useCallback(() => {
    if (!projectId) setScope(null);
    setVisit(previous => previous + 1);
  }, [projectId]);
  const answered = useRef(scope);
  useLayoutEffect(() => { answered.current = scope; }, [scope]);
  const refuseSession = useCallback(() => {
    if (request) setScope({ request, tenantId: null, organizations: [], failed: true });
  }, [request]);
  // Recheck the organization list before fetching any of its pages. An open project checks its own grant.
  useEffect(() => {
    if (!request || projectId) return;
    return refreshOnReturn(() => {
      // A list that was read and allowed stays while the membership is asked again; its pages are read after the answer.
      if (deskProjectPagesSettled(client, request)) {
        setVisit(previous => previous + 1);
        return;
      }
      // The query client can resume a paused cursor on reconnect even with
      // refetchOnReconnect disabled. Remove it before React renders the new visit.
      clearDeskProjectPages(client, request);
      retry();
    });
  }, [client, request, projectId, retry]);
  useEffect(() => {
    if (!request) {
      setScope(null);
      return;
    }
    const controller = new AbortController();
    void djangoFetch<Answer>(request.path, { method: 'GET', cache: 'no-store', signal: controller.signal }).then(result => {
      if (controller.signal.aborted) return;
      if (result.viewerId !== request.principalId) {
        setScope({ request, tenantId: null, organizations: [] });
        return;
      }
      // A web host serving another consumer than Django runs opens no workspace (fail closed, no tenant).
      const policy = findProfile(request.profile ?? undefined);
      const agrees = consumerAgrees(request.profile, result, policy?.requireNamedConsumer);
      const tenantId = agrees && isCrmUuid(result.tenantId) ? result.tenantId : null;
      const organizations = agrees ? organizationsFrom(result) : [];
      if (request.path === workspacePath()) {
        const same = JSON.stringify([answered.current?.tenantId ?? null, answered.current?.organizations ?? []]) === JSON.stringify([tenantId, organizations]);
        // The same organizations keep their lists and read them again. Any other answer builds the page anew, from nothing.
        if (same) renewDeskProjectPages(client, request);
        else clearDeskProjectPages(client, request);
      }
      setScope({ request, tenantId, organizations });
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      const code = error instanceof Error && error.name === 'APIError' && 'statusCode' in error ? error.statusCode : null;
      // A lost connection says nothing about the membership: an open project keeps what it knew.
      setScope(known => !accessRefused(error) && known && keeps(known, request) ? { ...known, request }
        : { request, tenantId: null, organizations: [], failed: true, denied: code === 403 });
    });
    return () => controller.abort();
  }, [client, request]);
  const current = scope && request && (scope.request === request || keeps(scope, request)) ? scope : null;
  // A membership refusal can precede every page-specific grant. Don't act on an old visit,
  // a network error or a narrower mailbox refusal. Only the organization list can deny all.
  useLayoutEffect(() => {
    if (!request || !current?.denied) return;
    reportCounts({});
    clearDeniedDeskAccess(client, request, projectId || null);
    clearDeniedDirectoryAccess(client, request, projectId || null);
  }, [client, current?.denied, projectId, reportCounts, request]);
  return {
    tenantId: fixedTenantId || current?.tenantId || null, organizations: current?.organizations ?? [],
    checking: Boolean(request && !current), failed: Boolean(current?.failed),
    denied: Boolean(current?.denied), retry, refuseSession,
  };
}

export function useWorkspaceTenant(fixedTenantId: string | null, resolveScope: boolean, projectId?: string | null): string | null {
  return useWorkspaceScope(fixedTenantId, resolveScope, projectId).tenantId;
}
