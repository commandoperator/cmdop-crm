'use client';

// V2 Settings. This file only wires data.
// - Mailbox: the viewer's readable routes in the project from the settings read; never a credential.
// - Team: the viewer alone; no member read exists yet, so no other person is listed and nobody can be invited.
// - Stages, field choices, lead sources, changes: the project's configuration where Sales is on, read apart from the mailbox, because a
//   project may have leads and no mail. An agent changes it with `configure`; nothing here writes.
// - Sending: review before every send, automatic off, open or stopped as the route says. No stop or resume
//   control here: those are writes that are not released.
import { useNavigate } from '@djangocfg/ui-core/hooks';
import { useSession } from '@djangocfg/api/auth';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from 'react';
import {
  SettingsDesk, type MailRoutes, type SchemaState, type SettingsDeskProps,
} from '@reforms-crm/ui';

import { crmWorkspaceConfiguration, crmWorkspaceInboxSenderUnmute, crmWorkspaceMailSettings } from '../_lib/api/generated/endpoints/crm/crm';
import { clearInactiveDeskProject, deskMailSettingsKey, deskMailThreadsKey, deskObligationsKey } from '../_lib/gateway/desk-query-cache.mjs';
import { ProjectAccess } from './project-access';
import { useWorkspaceScope } from './workspace-scope';
import { crmPaths, isMailSettingsPane, mailSettingsPane } from '../_lib/routes';
import { useOpenMenu, useReportNavCounts, useWorkspaceSearch } from './workspace-nav';
import { accessRefused } from './access-refused';
import { refreshOnReturn } from './refresh-on-return';
import { crmReviewedSalesAccess } from '../_lib/gateway/browser-reads';
import { readSettingsSchema } from './settings-schema';

const read = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;

const mutedDay = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

type View = Pick<SettingsDeskProps, 'pane' | 'phoneView' | 'onPane' | 'onBack'> & { onRetry: () => void };
type Visit = { tenantId: string | null; projectId: string; resolveScope: boolean; sales: boolean; principalId: string; sessionVersion: number };

type Identity = Pick<Visit, 'tenantId' | 'projectId' | 'principalId' | 'sessionVersion'>;

function useClearDeniedInbox(denied: boolean, { tenantId, projectId, principalId, sessionVersion }: Identity) {
  const client = useQueryClient();
  const reportCounts = useReportNavCounts();
  useLayoutEffect(() => {
    if (!denied) return;
    reportCounts({});
    clearInactiveDeskProject(client, { tenantId, projectId, principalId, sessionVersion });
  }, [denied, client, reportCounts, tenantId, projectId, principalId, sessionVersion]);
}

function SettingsVisit({ tenantId: fixedTenantId, projectId, resolveScope, sales, principalId, sessionVersion }: Visit) {
  const openMenu = useOpenMenu();
  const { shallow } = useNavigate();
  // A bare Settings URL opens the list on phones. Only the pane name belongs in history.
  const pane = mailSettingsPane(useWorkspaceSearch());
  const client = useQueryClient();
  const { tenantId, checking, failed, denied, retry: retryScope } = useWorkspaceScope(fixedTenantId, resolveScope, projectId);
  const queryKey = useMemo(() => tenantId
    ? deskMailSettingsKey({ tenantId, projectId, principalId, sessionVersion }) : null,
  [tenantId, projectId, principalId, sessionVersion]);

  // A project may lose a single route or the entire membership. On hosted pages,
  // verify the organization again before mounting a fresh mailbox read.
  const retry = useCallback(() => {
    if (!fixedTenantId) retryScope();
    else if (queryKey) void client.resetQueries({ queryKey });
  }, [client, queryKey, fixedTenantId, retryScope]);
  // On a return the page stays and is read again behind it; only a refusal takes it away.
  useEffect(() => refreshOnReturn(() => {
    if (!fixedTenantId) retryScope();
    if (queryKey) void client.invalidateQueries({ queryKey });
  }), [client, queryKey, fixedTenantId, retryScope]);

  const view: View = {
    pane: pane ?? 'mailbox', phoneView: pane ? 'detail' : 'list', onRetry: retry,
    onPane: next => {
      if (next !== pane && isMailSettingsPane(next)) shallow(crmPaths.settings(projectId, next));
    },
    onBack: () => {
      if (pane) shallow(crmPaths.settings(projectId), { replace: true });
      else openMenu();
    },
  };
  if (denied) return <ProjectAccess message="Project unavailable." />;
  if (!tenantId || !queryKey) {
    const state = checking ? 'loading' : failed ? 'unavailable' : 'denied';
    return <SettingsDesk {...view} viewer={undefined} routes={{ state }} />;
  }
  return <ProjectSettings key={tenantId} tenantId={tenantId} projectId={projectId}
    principalId={principalId} sessionVersion={sessionVersion} queryKey={queryKey} view={view} sales={sales} />;
}

const configurationReads = { receipt: crmReviewedSalesAccess, sales: crmReviewedSalesAccess, configuration: crmWorkspaceConfiguration };

function ProjectSettings({ tenantId, projectId, principalId, sessionVersion, queryKey, view, sales }: Identity & {
  tenantId: string; sales: boolean;
  queryKey: ReturnType<typeof deskMailSettingsKey>; view: View;
}) {
  const client = useQueryClient();
  const settings = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      try {
        const data = await crmWorkspaceMailSettings(tenantId, projectId, { signal, ...read });
        if (data.tenantId !== tenantId || data.projectId !== projectId || data.viewerId !== principalId)
          throw new Error('Settings for another scope were returned');
        return data;
      } catch (error) {
        // An outage keeps what was read. A refusal, or somebody else's answer, takes it out of the tab's memory too.
        if (!signal.aborted && (accessRefused(error) || (error instanceof Error && error.message === 'Settings for another scope were returned')))
          client.getQueryCache().find({ queryKey, exact: true })?.setState({ data: undefined, dataUpdatedAt: 0 });
        throw error;
      }
    },
    staleTime: 0, gcTime: 0, retry: false, refetchOnMount: 'always', networkMode: 'always',
    refetchOnWindowFocus: false, refetchOnReconnect: false,
  });

  const configuration = useQuery({
    queryKey: [...queryKey, 'configuration'],
    queryFn: ({ signal }) => readSettingsSchema({ tenantId, projectId, principalId }, signal, configurationReads),
    enabled: sales, staleTime: 0, gcTime: 0, retry: false, refetchOnMount: 'always', networkMode: 'always',
    refetchOnWindowFocus: false, refetchOnReconnect: false,
  });
  const schema: SchemaState | undefined = sales ? configuration.data ?? { state: configuration.isPending ? 'loading' : 'unavailable' } : undefined;

  const loading = settings.isPending;
  const denied = accessRefused(settings.error);
  const refused = denied || settings.error?.message === 'Settings for another scope were returned';
  const data = refused ? undefined : settings.data;
  useClearDeniedInbox(denied, { tenantId, projectId, principalId, sessionVersion });
  const routes: MailRoutes = data
    ? { state: 'ready', mailboxes: data.mailboxes, truncated: data.truncated }
    : { state: loading ? 'loading' : denied ? 'denied' : 'unavailable' };
  const [unmuting, setUnmuting] = useState<{ id: string; failed?: boolean } | null>(null);
  async function unmute(id: string) {
    if (unmuting && !unmuting.failed) return;
    setUnmuting({ id });
    try {
      const done = await crmWorkspaceInboxSenderUnmute(tenantId, projectId, id, { muted: false }, read);
      if (done.id !== id || done.muted) throw new Error('Another address was answered');
      const scope = { tenantId, projectId, principalId, sessionVersion };
      // Desk lists read before still show the sender as muted.
      void client.invalidateQueries({ queryKey: deskMailThreadsKey(scope) });
      void client.invalidateQueries({ queryKey: deskObligationsKey(scope), exact: true });
      client.setQueryData(queryKey, data && { ...data, muted: data.muted.filter(row => row.id !== id) });
      setUnmuting(null);
    } catch { setUnmuting({ id, failed: true }); }
  }
  return <SettingsDesk {...view} schema={schema} routes={routes} viewer={data?.viewer} muted={data ? {
    rows: data.muted.map(row => ({ id: row.id, address: row.address, since: mutedDay.format(new Date(row.since)) })), truncated: data.mutedTruncated,
    pending: unmuting && !unmuting.failed ? unmuting.id : undefined,
    message: unmuting?.failed ? 'We do not know if this was saved. Open Settings again to check.' : undefined, onUnmute: id => void unmute(id),
  } : undefined} />;
}

export function SignedInSettings({ tenantId, projectId, resolveScope = false, sales = false }: {
  tenantId: string | null; projectId: string; resolveScope?: boolean; sales?: boolean;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  if (!isAuthenticated || !principalId || (!tenantId && !resolveScope)) return <p role="status">No workspace available.</p>;
  const key = JSON.stringify([tenantId, principalId, sessionVersion, projectId]);
  return <SettingsVisit key={key} tenantId={tenantId} projectId={projectId} resolveScope={resolveScope} sales={sales}
    principalId={principalId} sessionVersion={sessionVersion} />;
}
