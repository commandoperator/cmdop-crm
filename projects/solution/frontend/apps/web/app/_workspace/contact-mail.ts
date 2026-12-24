import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { crmDirectoryAffiliations } from '../_lib/api/generated/endpoints/crm/crm';
import { purgeDirectoryScope } from '../_lib/gateway/directory-query-cache.mjs';
import { isCrmUuid } from '../_lib/routes';
import type { MailPerson, PeopleBookProps, PersonDetail } from '@reforms-crm/ui';

import { createWorkspaceSelection } from '../../../../profiles/workspace-desk.ts';
import { crmDirectoryAccess, crmWorkspaceInboxAccess } from '../_lib/gateway/browser-reads';
import { clearInactiveDeskProject, deskAccessKey, deskMailThreadsKey } from '../_lib/gateway/desk-query-cache.mjs';
import { checkDirectoryPage } from './directory-page';
import { latestSavedMessage, readMailSummaries, relatedThreads, when, WrongMailbox } from './mail-summaries';
import { useReportNavCounts } from './workspace-nav';

type Scope = { tenantId: string; projectId: string; principalId: string; sessionVersion: number };
type Selection = { id: string };
type Result = { selection: Selection } & (
  | { state: 'loading' | 'denied' | 'failed' }
  | { state: 'ready'; truncated: boolean; latest: ReturnType<typeof latestSavedMessage>; rows: NonNullable<PersonDetail['conversations']> }
);

function refused(error: unknown): error is Error & { statusCode: 401 | 403 } {
  return error instanceof Error && error.name === 'APIError' && 'statusCode' in error &&
    (error.statusCode === 401 || error.statusCode === 403);
}

// The inverse of Find conversations. No eager directory reads on opening mail.
// A return to the same sender is a new selection even if both addresses match.
export function useSenderCompanies(scope: Scope, source: string | null, contact: string | null | undefined,
  open: (id: string) => void, refuse: (expired: boolean) => void): MailPerson['companies'] {
  const client = useQueryClient();
  const { tenantId, projectId, principalId, sessionVersion } = scope;
  const selection = useMemo(() => source && isCrmUuid(contact) ? { source, contact } : null,
    [tenantId, projectId, principalId, sessionVersion, source, contact]);
  type Page = Awaited<ReturnType<typeof crmDirectoryAffiliations>>;
  const [result, setResult] = useState<{
    selection: typeof selection; page?: Page; state: 'loading' | 'failed' | 'ready';
  } | null>(null);
  const pending = useRef<AbortController | null>(null);
  function close() {
    pending.current?.abort();
    pending.current = null;
    setResult(null);
  }
  useLayoutEffect(() => {
    setResult(null);
    return () => {
      pending.current?.abort();
      pending.current = null;
    };
  }, [selection]);
  if (!selection) return;

  const current = result?.selection === selection ? result : null;
  const previous = current?.page;
  async function load() {
    if (!selection || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    const { signal } = request;
    const after = previous?.nextCursor;
    setResult({ selection, page: previous, state: 'loading' });
    try {
      const page = await crmDirectoryAffiliations(tenantId, projectId, 'contact', selection.contact,
        after ? { after } : undefined, { signal, validation: 'strict', expectedStatus: 200, cache: 'no-store' });
      if (signal.aborted) return;
      checkDirectoryPage(page, 'company', after ?? '');
      setResult({ selection, state: 'ready', page: previous
        ? { ...page, records: [...previous.records, ...page.records] } : page });
    } catch (error) {
      if (signal.aborted) return;
      if (refused(error)) {
        setResult(null);
        void purgeDirectoryScope(client, scope);
        refuse(error.statusCode === 401);
      } else setResult({ selection, page: previous, state: 'failed' });
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }

  if (current && previous) return {
    state: 'ready', items: previous.records, more: Boolean(previous.nextCursor), open, close,
    next: previous.nextCursor ? { state: current.state, load } : undefined,
  };
  if (current?.state === 'loading') return { state: 'loading', cancel: close };
  return { state: current ? 'failed' : 'idle', load };
}

// A directory visit alone must make no mail request. Keep only the matching links for this
// particular card visit. Reopening the contact (even A → B → A) requires a new user action.
export function useContactMail(scope: Scope, selection: Selection | null, refuseDirectory: () => void) {
  const client = useQueryClient();
  const reportCounts = useReportNavCounts();
  const [result, setResult] = useState<Result | null>(null);
  const pending = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    setResult(null);
    return () => {
      pending.current?.abort();
      pending.current = null;
    };
  }, [selection]);

  async function load() {
    if (!selection || pending.current) return;
    const request = new AbortController();
    const { signal } = request;
    pending.current = request;
    setResult({ state: 'loading', selection });
    function clearMail() {
      clearInactiveDeskProject(client, scope);
      reportCounts({});
    }
    try {
      // A contact can have been open for a long time. Renew both independent grants.
      const directory = await crmDirectoryAccess(scope.tenantId, scope.projectId, { signal });
      if (signal.aborted) return;
      if (!directory.read) return refuseDirectory();
    } catch (error) {
      if (signal.aborted) return;
      pending.current = null;
      if (refused(error)) return refuseDirectory();
      setResult({ state: 'failed', selection });
      return;
    }
    try {
      const select = createWorkspaceSelection(() => {}, crmWorkspaceInboxAccess);
      signal.addEventListener('abort', () => { void select(null); }, { once: true });
      const grant = await select({ ...scope, viewId: 'inbox', isAuthenticated: true });
      if (signal.aborted) return;
      if (!grant) throw new WrongMailbox();
      if (client.getQueryData(deskAccessKey(scope)) !== grant.data.accessRevision) clearMail();
      const page = await readMailSummaries(scope, signal);
      if (signal.aborted) return;
      // All mail may still have a fresh-looking list from before this sender's latest
      // conversation arrived. Retire that snapshot without caching other contacts here.
      client.removeQueries({ queryKey: deskMailThreadsKey(scope), exact: true, type: 'inactive' });
      // A name, address or a mention in the body is not a link. Django owns the match.
      const matches = relatedThreads(page.threads, selection.id);
      const rows = matches.map(row => ({
        id: row.sourceId, subject: row.subject, senderEmail: row.senderEmail, stamp: row.stamp, time: when(row.latestMessageAt), status: null,
      }));
      setResult({ state: 'ready', selection, truncated: page.truncated, latest: latestSavedMessage(matches), rows });
    } catch (error) {
      if (signal.aborted) return;
      const denied = refused(error) || error instanceof WrongMailbox;
      if (denied) clearMail();
      setResult({ state: denied ? 'denied' : 'failed', selection });
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }

  function hide() {
    pending.current?.abort();
    pending.current = null;
    setResult(null);
  }

  const current = result?.selection === selection ? result : null;
  const recentMail: PeopleBookProps['recentMail'] = !selection ? undefined
    : current?.state === 'ready' ? { state: 'ready', truncated: current.truncated, latest: current.latest, load, hide }
    : { state: current?.state ?? 'idle', load, hide };
  return { recentMail, conversations: current?.state === 'ready' ? current.rows : undefined };
}
