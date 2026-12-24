'use client';

import { useNavigate } from '@djangocfg/ui-core/hooks';
import { useSession } from '@djangocfg/api/auth';
import { useQueryClient } from '@tanstack/react-query';
import {
  PeopleBook, type DirectoryDetailState, type DirectoryKind, type DirectoryListState, type PeopleListState,
  type PersonDetailState,
} from '@reforms-crm/ui';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  crmDirectoryAffiliations, crmDirectoryCreate, crmDirectoryDetail, crmDirectoryList, crmDirectoryPresence, crmDirectoryRename, crmDirectorySearch,
} from '../_lib/api/generated/endpoints/crm/crm';
import { crmDirectoryAccess } from '../_lib/gateway/browser-reads';
import { readDirectoryListCached, purgeDirectoryScope } from '../_lib/gateway/directory-query-cache.mjs';
import { crmPaths, isCrmUuid } from '../_lib/routes.ts';
import { checkDirectoryPage } from './directory-page';
import { useContactChannels } from './contact-channels';
import { useNotes } from './notes';
import { useRecordLinks } from './record-links';
import { useContactMail } from './contact-mail';
import { useDuplicates } from './duplicates';
import { WorkspaceAccess } from './project-access';
import { keptBecause } from './kept-because';
import { useWorkspaceScope } from './workspace-scope';
import { refreshOnReturn } from './refresh-on-return';
import { useWorkspaceSearch, useOpenMenu } from './workspace-nav';

const read = (signal: AbortSignal) =>
  ({ signal, validation: 'strict', expectedStatus: 200, cache: 'no-store' }) as const;

function refused(error: unknown): error is Error & { statusCode: 401 | 403 } {
  return error instanceof Error && error.name === 'APIError' && 'statusCode' in error
    && (error.statusCode === 401 || error.statusCode === 403);
}

type Scope = { tenantId: string; projectId: string; principalId: string; sessionVersion: number };

type ReturnRow = { id: string; pages: number };
type Loaded = Extract<DirectoryListState, { state: 'ready' }> & { pages: number };
type Pending = { more?: 'loading' | 'failed' };

/** A name goes in a body: an address stands in server logs. */
function readPeople(scope: Pick<Scope, 'tenantId' | 'projectId'>, kind: DirectoryKind, search: string, after: string | null, signal: AbortSignal) {
  return search ? crmDirectorySearch(scope.tenantId, scope.projectId, kind, { search, after }, read(signal))
    : crmDirectoryList(scope.tenantId, scope.projectId, kind, after ? { after } : undefined, read(signal));
}

async function appendPage(scope: Scope, kind: DirectoryKind, list: Loaded, signal: AbortSignal): Promise<Loaded> {
  const after = list.nextCursor;
  if (!after) throw new Error('Unexpected directory cursor');
  const page = await readPeople(scope, kind, list.search ?? '', after, signal);
  checkDirectoryPage(page, kind, after);
  // Somebody renamed between two pages may come twice; one line is enough.
  const known = new Set(list.records.map(row => row.id));
  return { ...list, pages: list.pages + 1, records: [...list.records, ...page.records.filter(row => !known.has(row.id))], nextCursor: page.nextCursor };
}

function PeopleDirectory({ tenantId, projectId, principalId, sessionVersion, kind, requestedId, mail }: Scope & {
  mail: boolean;
  kind: DirectoryKind; requestedId: string | null;
}) {
  const queryClient = useQueryClient();
  const scope = useMemo(() => ({ tenantId, projectId, principalId, sessionVersion }),
    [tenantId, projectId, principalId, sessionVersion]);
  const { navigate } = useNavigate();
  const openMenu = useOpenMenu();
  // The URL owns the selection. Keep a refused card closed during the directory recheck.
  const [refusedId, setRefusedId] = useState<string | null>(null);
  const recordUnavailable = requestedId !== null && refusedId === requestedId;
  const selectedId = recordUnavailable ? null : requestedId;
  // Only a row picked in this mounted scope can request a return. Never replay old cursors.
  const picked = useRef<ReturnRow | null>(null);
  const [filter, setFilter] = useState({ search: '', attempt: 0, denied: false, restore: null as ReturnRow | null });
  const recheck = useCallback((restore: ReturnRow | null) => {
    setFilter(old => ({ ...old, attempt: old.attempt + 1, denied: false, restore }));
  }, []);
  useEffect(() => {
    // A history visit must renew access before reusing any pages from this tab.
    const revisit = () => {
      if (window.location.pathname !== crmPaths.people(projectId)) return;
      const params = new URLSearchParams(window.location.search);
      recheck(params.has('contact') || params.has('company') ? null : picked.current);
    };
    window.addEventListener('popstate', revisit);
    return () => window.removeEventListener('popstate', revisit);
  }, [projectId, recheck]);

  // Who may add a record here may take it out again. Undo stays until the next removal or a reload.
  const [mayRemove, setMayRemove] = useState(false);
  const [mayRename, setMayRename] = useState(false);
  const [mayLink, setMayLink] = useState(false);
  const [adding, setAdding] = useState<{ pending: boolean; message?: string } | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; pending: boolean; message?: string } | null>(null);
  const [removal, setRemoval] = useState<{ id: string; name: string; state: 'removing' | 'failed' | 'in-deal' | 'marked' | 'removed' | 'restoring' | 'not-restored' } | null>(null);
  const setPresence = async (id: string, name: string, present: boolean) => {
    if (removal?.state === 'removing' || removal?.state === 'restoring') return;
    setRemoval({ id, name, state: present ? 'restoring' : 'removing' });
    try {
      const done = await crmDirectoryPresence(tenantId, projectId, kind, id, { commandId: crypto.randomUUID(), present },
        { validation: 'strict', expectedStatus: 200, cache: 'no-store' });
      if (done.id !== id || done.present !== present) throw new Error('Another record was answered');
      picked.current = null;
      setCard(null);
      await purgeDirectoryScope(queryClient, scope);
      setRemoval(present ? null : { id, name, state: 'removed' });
      navigate(present ? (kind === 'contact' ? crmPaths.person(projectId, id) : crmPaths.company(projectId, id)) : crmPaths.peopleKind(projectId, kind),
        { replace: true, scroll: false });
      recheck(null);
    } catch (error) {
      setRemoval({ id, name, state: present ? 'not-restored' : keptBecause(error) ?? 'failed' });
    }
  };

  // A view owns its grant and its pages. A previous result cannot be rendered during a fresh check.
  const view = useMemo(() => ({ kind, ...filter }), [kind, filter]);
  type List = Loaded | Exclude<DirectoryListState, { state: 'ready' }>;
  const [result, setResult] = useState<Pending & { view: typeof view; list: List } | null>(null);
  const list: List = view.denied ? { state: 'denied' } : result?.view === view ? result.list : { state: 'loading' };
  const ready = list.state === 'ready';
  // A failed Back has no published rows. Resume its bounded search on Retry
  // or reconnect, but never carry that target into a card or a later refresh.
  const resume = !requestedId && !ready ? view.restore : null;
  const retry = useCallback(() => recheck(resume), [recheck, resume]);
  const selection = useMemo(() => ready && selectedId ? { view, id: selectedId } : null, [ready, view, selectedId]);
  const [card, setCard] = useState<Pending & { selection: NonNullable<typeof selection>; data: DirectoryDetailState } | null>(null);
  const detail: DirectoryDetailState | null = !selection ? null
    : card?.selection === selection ? card.data : { state: 'loading' };

  const more = useRef<AbortController | null>(null);
  const reading = useRef<AbortController | null>(null);
  const related = useRef<AbortController | null>(null);
  const showDetail = requestedId !== null && list.state !== 'denied' && list.state !== 'unavailable';
  const closeCard = () => {
    if (requestedId) navigate(crmPaths.peopleKind(projectId, kind), { replace: true, scroll: false });
    setRefusedId(null);
  };

  // A list refusal closes the entire directory. A missing record can produce the same 403, so
  // discard the cached pages and check access again before showing the remaining records.
  const refuse = useCallback((recordId: string | null = null) => {
    more.current?.abort();
    reading.current?.abort();
    related.current?.abort();
    setCard(null);
    picked.current = null;
    setRefusedId(recordId);
    setResult(null);
    void purgeDirectoryScope(queryClient, scope);
    if (recordId) recheck(null);
    else {
      setFilter(old => ({ ...old, search: '', denied: true, restore: null }));
    }
  }, [queryClient, scope, recheck]);

  useEffect(() => {
    if (view.denied) return;
    const active = new AbortController();
    setResult(null);
    void (async () => {
      const access = await crmDirectoryAccess(tenantId, projectId, read(active.signal));
      if (active.signal.aborted) return;
      if (!access.read) return refuse();
      setMayRemove(access.create);
      setMayRename(access.identityChange);
      setMayLink(access.relationChange);
      const page = await readDirectoryListCached(queryClient, scope, view.kind, view.search,
        (signal: AbortSignal) => readPeople(scope, view.kind, view.search, null, signal), { refresh: view.attempt > 0 });
      checkDirectoryPage(page, kind);
      let loaded: Loaded = { state: 'ready', search: view.search, records: page.records, nextCursor: page.nextCursor, pages: 1 };
      const target = view.restore;
      // Publish once. A refusal on any subsequent page must withdraw even the first page.
      while (target && !active.signal.aborted && loaded.nextCursor && loaded.pages < target.pages
        && !loaded.records.some(row => row.id === target.id)) {
        loaded = await appendPage(scope, kind, loaded, active.signal);
      }
      if (!active.signal.aborted) setResult({ view, list: loaded });
    })().catch(error => {
      if (active.signal.aborted) return;
      if (refused(error)) return refuse();
      setResult({ view, list: { state: 'unavailable' } });
    });
    return () => {
      active.abort();
      more.current?.abort();
    };
  }, [tenantId, projectId, scope, kind, view, queryClient, refuse]);

  useEffect(() => {
    setCard(null);
    if (!selection) return;
    const active = new AbortController();
    reading.current = active;
    const { id } = selection;
    // Either request can report a refusal after the other has already failed with a transient error.
    const failed = (error: unknown) => {
      if (active.signal.aborted) return;
      if (refused(error)) return refuse(error.statusCode === 403 ? id : null);
      setCard({ selection, data: { state: 'unavailable' } });
    };
    void Promise.all([
      crmDirectoryDetail(tenantId, projectId, kind, id, read(active.signal)).catch(failed),
      crmDirectoryAffiliations(tenantId, projectId, kind, id, undefined, read(active.signal)).catch(failed),
    ]).then(([record, affiliations]) => {
      if (active.signal.aborted || !record || !affiliations) return;
      if (record.id !== id || record.kind !== kind) throw new Error('Unexpected directory record');
      checkDirectoryPage(affiliations, kind === 'contact' ? 'company' : 'contact');
      setCard({ selection, data: { state: 'ready', record, affiliations } });
    }).catch(failed);
    return () => {
      active.abort();
      related.current?.abort();
    };
  }, [tenantId, projectId, kind, selection, refuse]);

  // A return asks for the grant and the first page again behind the shown list. The open card and what is being typed stay;
  // a refusal takes everything away, a lost connection nothing.
  const shownList = useRef(result);
  shownList.current = result;
  useEffect(() => {
    let last: AbortController | null = null;
    const stop = refreshOnReturn(() => {
      if (shownList.current?.view !== view || shownList.current.list.state !== 'ready') return retry();
      last?.abort();
      const active = last = new AbortController();
      void (async () => {
        const access = await crmDirectoryAccess(tenantId, projectId, read(active.signal));
        if (active.signal.aborted) return;
        if (!access.read) return refuse();
        setMayRemove(access.create);
        setMayRename(access.identityChange);
        setMayLink(access.relationChange);
        const page = await readDirectoryListCached(queryClient, scope, view.kind, view.search,
          (signal: AbortSignal) => readPeople(scope, view.kind, view.search, null, signal), { refresh: true });
        checkDirectoryPage(page, kind);
        if (active.signal.aborted) return;
        // Further pages were opened by hand; replacing the first one alone could repeat or lose a row.
        setResult(old => old?.view === view && !old.more && old.list.state === 'ready' && old.list.pages === 1
          ? { ...old, list: { ...old.list, records: page.records, nextCursor: page.nextCursor } } : old);
      })().catch(error => { if (!active.signal.aborted && refused(error)) refuse(); });
    });
    return () => { stop(); last?.abort(); };
  }, [tenantId, projectId, scope, kind, view, queryClient, refuse, retry]);

  function showMore() {
    if (list.state !== 'ready' || !list.nextCursor || result?.more === 'loading') return;
    setResult({ view, list, more: 'loading' });
    const active = new AbortController();
    more.current?.abort();
    more.current = active;
    void appendPage(scope, kind, list, active.signal)
      .then(loaded => {
        if (!active.signal.aborted) setResult({ view, list: loaded });
      }).catch(error => {
        if (active.signal.aborted) return;
        if (refused(error)) return refuse();
        setResult({ view, list, more: 'failed' });
      });
  }

  /** One name for every project of the organization, saved at the version shown. */
  async function rename(name: string): Promise<boolean> {
    if (!selection || detail?.state !== 'ready' || renaming?.pending) return false;
    const { id, version } = detail.record;
    const visit = selection;
    setRenaming({ id, pending: true });
    try {
      const record = await crmDirectoryRename(tenantId, projectId, kind, id, { commandId: crypto.randomUUID(), expectedVersion: version, name },
        { validation: 'strict', expectedStatus: 200, cache: 'no-store' });
      if (record.id !== id) throw new Error('Another record was answered');
      setRenaming(null);
      setCard(old => old?.selection === visit && old.data.state === 'ready' ? { ...old, data: { ...old.data, record } } : old);
      setResult(old => old && old.list.state === 'ready' ? { ...old, list: { ...old.list,
        records: old.list.records.map(row => row.id === id ? { ...row, name: record.name, version: record.version } : row) } } : old);
      await purgeDirectoryScope(queryClient, scope);
      return true;
    } catch (error) {
      if (refused(error)) { setRenaming(null); refuse(error.statusCode === 403 ? id : null); return false; }
      const code = error instanceof Error && 'statusCode' in error ? error.statusCode : 0;
      setRenaming({ id, pending: false, message: code === 409 ? 'This record changed. Open it again before you edit it.'
        : code === 400 ? 'This name cannot be saved.' : 'We do not know if the name was saved. Open the card again.' });
      return false;
    }
  }

  /** Add by hand: the new card opens, where an address and a link can follow. */
  async function create(name: string): Promise<boolean> {
    if (adding?.pending) return false;
    setAdding({ pending: true });
    try {
      const record = await crmDirectoryCreate(tenantId, projectId, kind, { commandId: crypto.randomUUID(), name },
        { validation: 'strict', expectedStatus: 200, cache: 'no-store' });
      if (record.kind !== kind) throw new Error('Another record was answered');
      setAdding(null);
      await purgeDirectoryScope(queryClient, scope);
      picked.current = null;
      navigate(kind === 'contact' ? crmPaths.person(projectId, record.id) : crmPaths.company(projectId, record.id), { scroll: false });
      setFilter(old => ({ ...old, search: '' }));
      recheck(null);
      return true;
    } catch (error) {
      if (refused(error)) { setAdding(null); refuse(); return false; }
      const code = error instanceof Error && 'statusCode' in error ? error.statusCode : 0;
      setAdding({ pending: false, message: code === 400 ? 'This name cannot be saved.' : 'We do not know if it was saved. Search for the name before you add it again.' });
      return false;
    }
  }

  /** The first page of links again, after one changed. */
  function rereadLinks() {
    const visit = selection;
    if (!visit) return;
    related.current?.abort();
    const active = new AbortController();
    related.current = active;
    void purgeDirectoryScope(queryClient, scope);
    void crmDirectoryAffiliations(tenantId, projectId, kind, visit.id, undefined, read(active.signal)).then(affiliations => {
      if (active.signal.aborted) return;
      checkDirectoryPage(affiliations, kind === 'contact' ? 'company' : 'contact');
      setCard(old => old?.selection === visit && old.data.state === 'ready' ? { selection: visit, data: { ...old.data, affiliations } } : old);
    }).catch(error => {
      if (active.signal.aborted) return;
      if (refused(error)) return refuse(error.statusCode === 403 ? visit.id : null);
      setCard({ selection: visit, data: { state: 'unavailable' } });
    });
  }

  function moreAffiliations() {
    if (!selection || detail?.state !== 'ready' || card?.more === 'loading') return;
    const after = detail.affiliations.nextCursor;
    if (!after) return;
    setCard({ selection, data: detail, more: 'loading' });
    const active = new AbortController();
    related.current?.abort();
    related.current = active;
    void crmDirectoryAffiliations(tenantId, projectId, kind, selection.id,
      { after }, read(active.signal))
      .then(page => {
        if (active.signal.aborted) return;
        checkDirectoryPage(page, kind === 'contact' ? 'company' : 'contact', after);
        setCard({ selection, data: { ...detail, affiliations: {
          records: [...detail.affiliations.records, ...page.records], nextCursor: page.nextCursor,
        } } });
      }).catch(error => {
        if (active.signal.aborted) return;
        if (refused(error)) return refuse(error.statusCode === 403 ? selection.id : null);
        setCard({ selection, data: detail, more: 'failed' });
      });
  }

  const channels = useContactChannels(tenantId, projectId,
    kind === 'contact' && detail?.state === 'ready' ? selection : null, refuse, true);
  const { recentMail, conversations } = useContactMail(scope,
    mail && kind === 'contact' && detail?.state === 'ready' ? selection : null, refuse);

  const notes = useNotes(tenantId, projectId, kind, detail?.state === 'ready' && selection ? selection.id : null);

  const linking = useRecordLinks(tenantId, projectId, kind, detail?.state === 'ready' && selection ? selection.id : null,
    detail?.state === 'ready' ? detail.affiliations.records : [], { link: mayLink, create: mayRemove }, rereadLinks, refuse);

  const { duplicates, merges, ...merging } = useDuplicates(tenantId, projectId, kind === 'contact' && detail?.state === 'ready' && selection ? selection.id : null, survivor => {
    picked.current = null;
    void purgeDirectoryScope(queryClient, scope).then(() => {
      navigate(crmPaths.person(projectId, survivor), { replace: true, scroll: false });
      recheck(null);
    });
  });

  const peopleList: PeopleListState = list.state === 'ready'
    ? { state: 'ready', rows: list.records.map(record => ({ id: record.id, name: record.name })) }
    : list;
  const peopleDetail: PersonDetailState = recordUnavailable ? { state: 'denied' }
    : !detail ? { state: selectedId && list.state === 'loading' ? 'loading' : 'empty' }
    : detail.state !== 'ready' ? detail
    : { state: 'ready', person: {
        id: detail.record.id,
        name: detail.record.name,
        line: kind === 'contact' ? 'Contact' : 'Company',
        fields: [],
        duplicates,
        merges,
        conversations,
        related: {
          title: kind === 'contact' ? 'Companies' : 'People',
          items: detail.affiliations.records.map(record => ({ id: record.id, name: record.name })),
          hasMore: Boolean(detail.affiliations.nextCursor), moreState: card?.more,
        },
      } };

  return (
    <PeopleBook
      list={peopleList}
      selectedId={selection?.id ?? null}
      returnToId={!requestedId && ready ? view.restore?.id : undefined}
      detail={peopleDetail}
      rename={mayRename && detail?.state === 'ready' ? {
        onRename: rename, pending: renaming?.id === detail.record.id && renaming.pending,
        message: renaming?.id === detail.record.id ? renaming.message : undefined,
      } : undefined}
      remove={mayRemove && detail?.state === 'ready' ? {
        onRemove: () => void setPresence(detail.record.id, detail.record.name, false),
        state: removal?.id === detail.record.id && (removal.state === 'removing' || removal.state === 'failed' || removal.state === 'in-deal' || removal.state === 'marked')
          ? removal.state : undefined,
      } : undefined}
      removed={removal && (removal.state === 'removed' || removal.state === 'restoring' || removal.state === 'not-restored') ? {
        name: removal.name, state: removal.state, onUndo: () => void setPresence(removal.id, removal.name, true),
      } : undefined}
      create={mayRemove && ready ? { onCreate: create, pending: adding?.pending, message: adding?.message } : undefined}
      linking={linking}
      {...merging}
      channels={channels}
      notes={notes}
      recentMail={recentMail}
      onOpenConversation={id => navigate(crmPaths.mailThread(projectId, id, 'all'))}
      phoneView={showDetail ? 'detail' : 'list'}
      kinds={[{ value: 'contact', label: 'Contacts' }, { value: 'company', label: 'Companies' }]}
      kind={kind}
      search={view.search}
      onSearch={next => {
        picked.current = null;
        if (next === view.search) recheck(null);
        else setFilter(old => ({ ...old, search: next, restore: null }));
        closeCard();
      }}
      hasMore={list.state === 'ready' && Boolean(list.nextCursor)}
      onRetry={retry}
      moreState={result?.more}
      onMore={showMore}
      onMoreRelated={moreAffiliations}
      onOpenRelated={id => navigate(kind === 'contact' ? crmPaths.company(projectId, id) : crmPaths.person(projectId, id), { scroll: false })}
      onSelect={id => {
        if (list.state !== 'ready') return;
        picked.current = { id, pages: list.pages };
        setRefusedId(null);
        if (id !== requestedId) navigate(kind === 'contact' ? crmPaths.person(projectId, id) : crmPaths.company(projectId, id), { scroll: false });
      }}
      onBack={showDetail ? () => {
        if (picked.current?.id === requestedId) recheck(picked.current);
        closeCard();
      } : openMenu}
    />
  );
}

export function SignedInPeople({ tenantId: fixedTenantId, projectId, resolveScope = false }: {
  tenantId: string | null; projectId: string; resolveScope?: boolean; sales?: boolean;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const { tenantId, checking, failed, denied, retry } = useWorkspaceScope(fixedTenantId, resolveScope, projectId);
  const params = useWorkspaceSearch();
  const kind: DirectoryKind = params.get('kind') === 'company' ? 'company' : 'contact';
  const id = params.get(kind);
  const requestedId = isCrmUuid(id) && params.getAll(kind).length === 1 && !params.has(kind === 'contact' ? 'company' : 'contact')
    ? id : null;
  if (!isAuthenticated || !principalId) return <p role="status">No workspace available.</p>;
  if (!tenantId) return <WorkspaceAccess checking={checking} failed={failed} denied={denied} retry={retry} />;
  // Changing directory kind also discards its search, pages and in-flight card.
  const key = JSON.stringify([tenantId, principalId, sessionVersion, projectId, kind]);
  return (
    <>
      {/* PeopleBook (V2) carries the heading and its own sidebar back to the Desk. */}
      <PeopleDirectory key={key} mail={resolveScope} tenantId={tenantId} projectId={projectId} kind={kind} requestedId={requestedId}
          principalId={principalId} sessionVersion={sessionVersion} />
    </>
  );
}
