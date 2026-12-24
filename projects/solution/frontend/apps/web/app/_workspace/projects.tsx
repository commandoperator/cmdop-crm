'use client';

import { useAuth, useSession } from '@djangocfg/api/auth';
import { Button, Link } from '@djangocfg/ui-core';
import { useNavigate } from '@djangocfg/ui-core/hooks';
import { ProjectPicker, ProjectRow } from '@reforms-crm/ui';
import { crmPaths, mailQueue } from '../_lib/routes.ts';
import { InquiryList, InquiryContact, queueHref } from './inquiries';
import { MailDesk } from './mail-desk';
import { useProjectPickerReturn, useReportNavCounts, type ProjectPick } from './workspace-nav';
import { accessRefused, noAnswer } from './access-refused';
import { refreshOnReturn } from './refresh-on-return';
import { ProjectAccess, ProjectPane, WorkspaceAccess } from './project-access';
import { useWorkspaceScope } from './workspace-scope';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { createWorkspaceSelection } from '../../../../profiles/workspace-desk.ts';
import { crmWorkspaceInboxProjects } from '../_lib/api/generated/endpoints/crm/crm';
import { crmWorkspaceInboxAccess } from '../_lib/gateway/browser-reads';
import {
  DESK_GC_MS, DESK_LIST_STALE_MS, clearDeskProjectPages, deskAccessKey, deskMailThreadsKey,
  deskObligationsKey, deskPeopleAccessKey, deskProjectsKey, cancelPausedInboxReads, purgeDeskScope,
} from '../_lib/gateway/desk-query-cache.mjs';

type Page = Awaited<ReturnType<typeof crmWorkspaceInboxProjects>>;
type Identity = { tenantId: string; principalId: string; sessionVersion: number };

/** `organization`: the organization's name when a person sees several; its list is then headed by that name. */
function ProjectList({ tenantId, principalId, sessionVersion, organization, workspace, sales = false }: Identity & {
  organization?: string; sales?: boolean;
  workspace?: { restore: ProjectPick | null; refusedPage: (tenant: string) => void; refuseSession: () => void };
}) {
  const client = useQueryClient();
  const section = useRef<HTMLElement>(null);
  const { remember } = useProjectPickerReturn();
  const [target, setTarget] = useState(() => workspace?.restore?.tenantId === tenantId ? workspace.restore : null);
  const [pages, setPages] = useState<(string | undefined)[]>([undefined]);
  const after = pages[pages.length - 1];
  // A previous page has a different cursor. Its links and Next button do not belong to this page.
  const query = useQuery({
    queryKey: deskProjectsKey({ tenantId, principalId, sessionVersion }, after ?? ''),
    queryFn: async ({ signal }): Promise<Page | null> => {
      const data = await crmWorkspaceInboxProjects(tenantId, after ? { after } : undefined, {
        signal, validation: 'strict', expectedStatus: 200, cache: 'no-store',
      }).catch((error: unknown) => {
        // Replace any cached result even if the refusal arrived during a background read.
        if (error instanceof Error && error.name === 'APIError' && 'statusCode' in error && error.statusCode === 403) return null;
        throw error;
      });
      if (!data) return null;
      if (data.viewerId !== principalId || data.tenantId !== tenantId) throw new Error('Projects for another scope');
      if (data.nextCursor && pages.includes(data.nextCursor)) throw new Error('Repeated project cursor');
      return data;
    },
    // A grant can change even during a quick round trip to the next page.
    staleTime: workspace ? 0 : DESK_LIST_STALE_MS, gcTime: DESK_GC_MS, retry: false,
    // Hosted pages wait for the workspace lookup on return. A fixed tenant has no such lookup.
    refetchOnWindowFocus: !workspace, refetchOnReconnect: !workspace,
  });
  const expired = query.error?.name === 'APIError' && 'statusCode' in query.error && query.error.statusCode === 401;
  const refused = query.data === null;
  const refuseSession = workspace?.refuseSession;
  const refusedPage = workspace?.refusedPage;
  useLayoutEffect(() => {
    if (expired && refuseSession) refuseSession();
    if (refused || expired) {
      // Clear earlier pages of this tenant. The active observer keeps its refusal until a fresh lookup.
      const prefix = deskProjectsKey({ tenantId, principalId, sessionVersion }).slice(0, -1);
      client.removeQueries({ queryKey: prefix, type: 'inactive' });
    }
    if (refused && !expired) refusedPage?.(tenantId);
  }, [refused, expired, refuseSession, refusedPage, tenantId, principalId, sessionVersion, client]);
  // Follow only cursors returned on this visit. Suppress intermediate pages while
  // looking for the selected project, and never follow a failed or paused query.
  const fresh = query.isSuccess && !query.isFetching && !query.isPaused ? query.data : null;
  // A page that was already shown stays while it is read again and when no answer comes. Another page is not shown before its own answer.
  const shown = useRef<string | null>(null);
  useLayoutEffect(() => { if (fresh) shown.current = after ?? ''; }, [fresh, after]);
  const held = !target && Boolean(query.data) && shown.current === (after ?? '') && (query.isSuccess || noAnswer(query.error));
  const picked = target && fresh?.projects.find(row => row.projectId === target.projectId);
  const next = target && !picked && pages.length < target.depth ? fresh?.nextCursor : null;
  useLayoutEffect(() => {
    if (!target || !fresh) return;
    if (next) {
      setPages([...pages, next]);
      return;
    }
    setTarget(null);
    // A slower organization must not steal focus from another list.
    if (picked && (picked.mailConnected || sales) && document.activeElement === document.body) {
      const href = picked.mailConnected ? crmPaths.inbox(picked.projectId) : crmPaths.salesLeads(picked.projectId);
      section.current?.querySelector<HTMLAnchorElement>(`a[href="${href}"]`)?.focus();
    }
  }, [target, fresh, picked, next, pages, sales]);
  if ((refused || expired) && workspace) return null;
  if (refused || expired) return <>
    <p role="status">Projects unavailable for this organization.</p>
    <Button variant="outline" type="button" disabled={query.isFetching}
      onClick={() => void query.refetch()}>Retry</Button>
  </>;
  const result = query.isPaused ? { state: 'paused' as const }
    : next || query.isPending || (query.isFetching && !held) ? { state: 'loading' as const }
    : (query.isError && !held) || !query.data ? { state: 'error' as const } : { state: 'ready' as const, data: query.data };

  function changePage(cursors: (string | undefined)[]) {
    setTarget(null);
    setPages(cursors);
    section.current?.focus();
  }
  return (
    <section ref={section} tabIndex={-1} className="min-w-0"
      aria-label={organization === undefined ? 'Projects' : organization || 'Organization'}>
      {organization !== undefined && <h2>{organization || 'Organization'}</h2>}
      {result.state === 'paused' && <p role="status">Waiting for a connection to load projects…</p>}
      {result.state === 'loading' && <p role="status">Loading projects…</p>}
      {result.state === 'error' && <>
        <p role="status">Projects could not be loaded.</p>
        <Button variant="outline" type="button" disabled={query.isFetching} onClick={() => void query.refetch()}>Retry</Button>
      </>}
      {result.state === 'ready' && <>
        {result.data.projects.length ? (
          <ul aria-label="Projects">
            {result.data.projects.map(({projectId, displayName, mailConnected}) => (
              <ProjectRow key={projectId} name={displayName}
                // A business may work with leads before its mail is connected; Leads checks its own grant.
                {...(mailConnected ? { href: crmPaths.inbox(projectId) } : sales ? { href: crmPaths.salesLeads(projectId), opens: 'leads' } : {})}
                onOpen={() => {
                  if (workspace) remember({ tenantId, projectId, depth: pages.length });
                }} />
            ))}
          </ul>
        ) : <p role="status">No projects available.</p>}
      </>}
      {result.state !== 'paused' && result.state !== 'loading' && (pages.length > 1 || (result.state === 'ready' && result.data.nextCursor)) && (
        <nav aria-label="Project pages" className="flex justify-center gap-3 py-3">
          {pages.length > 1 && (
            <Button variant="outline" type="button" className="min-h-11 rounded-md border px-4"
              onClick={() => changePage(pages.slice(0, -1))}>Previous page</Button>
          )}
          {result.state === 'ready' && result.data.nextCursor && (
            <Button variant="outline" type="button" className="min-h-11 rounded-md border px-4"
              onClick={() => changePage([...pages, result.data.nextCursor!])}>Next page</Button>
          )}
        </nav>
      )}
    </section>
  );
}

type InboxRoute = { projectId: string; sourceId?: string; after?: string; mail?: boolean };

function ProjectInbox({ identity, projectId, sourceId, after, mail = false, sales = false }: InboxRoute & {
  identity: Identity; sales?: boolean;
}) {
  const { tenantId, principalId, sessionVersion } = identity;
  const reportCounts = useReportNavCounts();
  const { shallow } = useNavigate();
  const queryClient = useQueryClient();
  // Only the revision ID survives a recheck. The page key resets it on a new source, project or session.
  const draftPin = useRef('');
  type Grant = {
    revision: number; accessRevision: string; checkedListAt?: number; resume?: { id: string };
    check: () => void; refuse: (level: 'project' | 'thread') => void;
  };
  const [state, setState] = useState<'loading' | 'error' | Grant>('loading');
  useEffect(() => {
    let revision = 0;
    let mounted = true;
    const scope = { tenantId, projectId, principalId, sessionVersion };
    const select = createWorkspaceSelection(() => {}, crmWorkspaceInboxAccess);
    const key = deskAccessKey(scope);
    // An unused cache entry can expire while the page stays open.
    let granted = queryClient.getQueryData<string>(key);
    // Keep the same marker through repeated checks until the reader can
    // resolve the pending selection. A changed grant discards it.
    let resume: Grant['resume'];
    function closeThread() {
      if (!mail || sourceId || window.location.pathname.replace(/\/$/, '') !== crmPaths.inbox(projectId)) return;
      // Read at the time of refusal. The original grant may predate the current conversation.
      const params = new URLSearchParams(window.location.search);
      // This changes only the current page's query. A Next route transition
      // can leave the old thread in the URL while the new mailbox mounts.
      if (params.has('thread')) shallow(crmPaths.deskQueue(projectId, mailQueue(params.get('queue'))), { replace: true });
    }
    const current = (request: number) => mounted && request === revision;
    // A denied thread may be the only inaccessible route. Reopen the list only after a new grant.
    function refuse(level: 'project' | 'thread') {
      if (!mounted) return;
      const request = ++revision;
      void select(null);
      closeThread();
      granted = undefined;
      resume = undefined;
      reportCounts({});
      setState(level === 'thread' ? 'loading' : 'error');
      void purgeDeskScope(queryClient, scope).then(() => {
        if (level === 'thread' && current(request)) void check();
      });
    }
    async function check(returning = false) {
      const request = ++revision;
      // Stop the old inquiry read and close any review before rechecking its grant.
      if (sourceId) setState('loading');
      try {
        const receipt = await select({ ...scope, viewId: 'inbox', isAuthenticated: true });
        if (!current(request)) return;
        if (!receipt) return refuse('project');
        const { accessRevision } = receipt.data;
        let checkedListAt: number | undefined;
        if (mail && !sourceId && granted !== accessRevision) {
          // A grant change can leave the project readable but revoke the selected mailbox.
          resume = undefined;
          if (granted !== undefined) closeThread();
          reportCounts({});
          setState('loading');
          await purgeDeskScope(queryClient, scope);
          if (!current(request)) return;
          granted = accessRevision;
          queryClient.setQueryData(key, accessRevision);
        } else if (returning && mail && !sourceId) {
          // A window can regain focus without a visibility change. After the same grant,
          // refresh only expired lists and directory access. Leave the open body alone.
          await Promise.all([deskMailThreadsKey(scope), deskObligationsKey(scope), deskPeopleAccessKey(scope)]
            .map(queryKey => queryClient.refetchQueries(
              { queryKey, exact: true, type: 'active', stale: true }, { cancelRefetch: false },
            )));
          if (!current(request)) return;
          // Query observers may receive the list update after the desk becomes visible again.
          const list = queryClient.getQueryState(deskMailThreadsKey(scope));
          if (list) checkedListAt = Math.max(list.dataUpdatedAt, list.errorUpdatedAt);
        }
        setState({ revision: request, accessRevision, checkedListAt, resume, check, refuse });
      } catch (error) {
        if (!current(request)) return;
        // A lost connection says nothing about the grant. The page stays, and the next list refresh asks again.
        if (granted !== undefined && mail && !sourceId && !accessRefused(error)) return;
        refuse('project');
      }
    }
    const stop = refreshOnReturn(() => {
      if (mail && !sourceId) {
        const paused = cancelPausedInboxReads(queryClient, scope);
        if (paused) resume = { id: paused };
        // The mail stays on the page while the grant is asked again: every read and write asks Django for it anyway, and a
        // refusal below removes the page and its cache at once.
      }
      void check(true);
    });
    check();
    return () => {
      mounted = false;
      stop();
      void select(null);
    };
  }, [tenantId, projectId, principalId, sessionVersion, queryClient, sourceId, mail, reportCounts, shallow]);
  // Signed preview and production: after the access check the page is the accepted desk alone; the shell has the menu.
  if (mail && !sourceId && typeof state !== 'object')
    return <ProjectAccess message={state === 'loading' ? 'Checking project access…' : 'Inbox unavailable.'}
      leads={sales && state === 'error' ? crmPaths.salesLeads(projectId) : undefined} />;
  if (mail && !sourceId && typeof state === 'object')
    return <MailDesk key={state.accessRevision} checkedListAt={state.checkedListAt} resume={state.resume}
      onDenied={state.refuse} onRefresh={state.check}
      tenantId={tenantId} projectId={projectId} principalId={principalId} sessionVersion={sessionVersion} sales={sales} />;
  return (
    <ProjectPane label={sourceId ? 'Inquiry' : 'Project inbox'}>
      {sourceId
        ? <Link prefetch={false} href={queueHref(projectId, after)}>Back to inbox</Link>
        : <nav aria-label="Project pages" className="flex gap-4">
            <Link prefetch={false} href={crmPaths.projects()}>All projects</Link>
            <Link prefetch={false} href={crmPaths.people(projectId)}>People</Link>
          </nav>}
      <h1 className="text-xl font-semibold">{typeof state !== 'object' ? 'Project access' : sourceId ? 'Inquiry' : 'Project inbox'}</h1>
      {state === 'loading' && <p role="status">Checking project access…</p>}
      {state === 'error' && <p role="status">Project unavailable.</p>}
      {typeof state === 'object' && (sourceId ? (
        <InquiryContact key={state.revision} draftPin={draftPin} tenantId={tenantId} projectId={projectId} sourceId={sourceId} />
      ) : (
        <InquiryList key={state.revision} tenantId={tenantId} projectId={projectId} viewerId={principalId} after={after} />
      ))}
    </ProjectPane>
  );
}

export function SignedInProjects({ tenantId: fixedTenantId, projectId, sourceId, after, resolveScope = false, sales = false }: {
  tenantId: string | null; resolveScope?: boolean; projectId?: string; sourceId?: string; after?: string;
  /** The Sales pages are served on this host (CRM_WEB_SALES_HOST). */
  sales?: boolean;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const { user, logout } = useAuth();
  const client = useQueryClient();
  const { tenantId, organizations, checking, failed, denied, retry, refuseSession } = useWorkspaceScope(fixedTenantId, resolveScope, projectId);
  useLayoutEffect(() => {
    if (!projectId && (checking || failed) && principalId) clearDeskProjectPages(client, { principalId, sessionVersion });
  }, [projectId, checking, failed, client, principalId, sessionVersion]);
  const unavailable = <p role="status">No workspace available.</p>;
  if (projectId) {
    if (!isAuthenticated || !principalId || !tenantId) {
      if (!resolveScope || sourceId) return <ProjectAccess message="No workspace available." />;
      return <WorkspaceAccess checking={checking} failed={failed} denied={denied} retry={retry} />;
    }
    const key = JSON.stringify([tenantId, principalId, sessionVersion, projectId, sourceId, after]);
    return <ProjectInbox key={key} identity={{ tenantId, principalId, sessionVersion }}
      projectId={projectId} sourceId={sourceId} after={after} mail={resolveScope} sales={sales} />;
  }

  // Rows that were read and allowed stay through a recheck of the memberships; after any refusal or failure they go first (workspace-scope.ts).
  if (!isAuthenticated || !principalId) return <ProjectPicker showHint={false}>{unavailable}</ProjectPicker>;
  // The profile can lag a session change. Keep sign-out available without showing the previous address.
  const account = { email: user && String(user.id) === principalId ? user.email : null, signOut: logout };
  if (checking) return <ProjectPicker account={account} showHint={false}><p role="status">Checking workspace access…</p></ProjectPicker>;
  if (failed) return (
    <ProjectPicker account={account} showHint={false}>
      <div>
        <p role="status">{denied
          ? 'You’re signed in. Ask your administrator for workspace access.'
          : 'Workspace could not be loaded.'}</p>
        <Button variant="outline" type="button" onClick={retry}>{denied ? 'Check access again' : 'Retry'}</Button>
      </div>
    </ProjectPicker>
  );
  const groups = tenantId ? [{ tenantId, name: undefined }] : organizations.length > 1 ? organizations : [];
  if (!groups.length) return <ProjectPicker account={account} showHint={false}>{unavailable}</ProjectPicker>;
  if (tenantId && (!resolveScope || fixedTenantId)) return (
    <ProjectPicker account={account}>
      <ProjectList tenantId={tenantId} principalId={principalId} sessionVersion={sessionVersion} sales={sales} />
    </ProjectPicker>
  );
  return <WorkspaceProjects key={JSON.stringify([principalId, sessionVersion, groups])}
    {...{ account, groups, principalId, sessionVersion, retry, refuseSession, sales }} />;
}

// Refusals share a single membership lookup. Keep permitted lists mounted. After a refusal
// the next workspace check discards the refusal set together with the picker.
function WorkspaceProjects({ account, groups, principalId, sessionVersion, retry, refuseSession, sales }: Omit<Identity, 'tenantId'> & {
  sales: boolean;
  account: { email?: string | null; signOut: () => void };
  groups: readonly { tenantId: string; name?: string }[];
  retry: () => void;
  refuseSession: () => void;
}) {
  // Each newly mounted list takes its own initial target. A list that stays through a recheck keeps its page.
  const { selected: restore, remember } = useProjectPickerReturn();
  useLayoutEffect(() => { remember(null); }, [remember]);
  const [refused, setRefused] = useState<readonly string[]>([]);
  const refusedPage = useCallback((id: string) => {
    setRefused(previous => previous.includes(id) ? previous : [...previous, id]);
  }, []);
  return (
    <ProjectPicker account={account} access={{ refused: refused.length, total: groups.length, retry }}>
      {groups.map(({ tenantId, name }) => refused.includes(tenantId) ? null : (
        <ProjectList key={tenantId} tenantId={tenantId} principalId={principalId} sessionVersion={sessionVersion}
          organization={name} sales={sales} workspace={{ restore, refusedPage, refuseSession }} />
      ))}
    </ProjectPicker>
  );
}
