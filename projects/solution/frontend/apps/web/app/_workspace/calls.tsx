'use client';

import { useSession } from '@djangocfg/api/auth';
import { useNavigate } from '@djangocfg/ui-core/hooks';
import { CallsDesk, NewCallDialog, type CallDetailState, type CallListState, type CallQueue, type NewCallPeople, type NewCallPerson } from '@reforms-crm/ui';
import dynamic from 'next/dynamic';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';

import {
  crmCallsAccess, crmCallsDetail, crmCallsEnd, crmCallsEnter, crmCallsList, crmCallsReleaseSeat, crmCallsStart, crmDirectorySearch, crmDirectoryList,
} from '../_lib/api/generated/endpoints/crm/crm';
import type { CallDetail } from '../_lib/api/generated/models/callDetail.zod';
import type { CallRow } from '../_lib/api/generated/models/callRow.zod';
import { crmPaths, isCrmUuid } from '../_lib/routes.ts';
import { detailView, rowView } from './calls-view';
import { ProjectAccess, WorkspaceAccess } from './project-access';
import { refreshOnReturn } from './refresh-on-return';
import { useOpenMenu, useWorkspaceSearch } from './workspace-nav';
import { useWorkspaceScope } from './workspace-scope';

// The media library is large: only an opened call loads it.
const StaffCall = dynamic(() => import('./calls-room').then(x => x.StaffCall), { ssr: false });

const strict = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const codeOf = (error: unknown) => (error instanceof Error && 'statusCode' in error ? error.statusCode : null);
const refused = (error: unknown) => [401, 403, 404].includes(codeOf(error) as number);
const unknown = { live: { state: 'unknown' }, 'follow-up': { state: 'unknown' }, all: { state: 'unknown' } } as const;
const queues: readonly CallQueue[] = ['live', 'follow-up', 'all'];

type Props = { tenantId: string; projectId: string; brand: string; queue: CallQueue; callId: string | null };
type Loaded = Readonly<{ calls: readonly CallRow[] }>;

function Calls({ tenantId, projectId, brand, queue, callId }: Props) {
  const { navigate } = useNavigate();
  const openMenu = useOpenMenu();
  const [access, setAccess] = useState<'checking' | 'yes' | 'no' | 'closed' | 'failed'>('checking');
  const [list, setList] = useState<Loaded | 'loading' | 'unavailable' | 'denied'>('loading');
  const [detail, setDetail] = useState<CallDetail | 'loading' | 'unavailable' | null>(null);
  const [visit, setVisit] = useState(0);
  const again = useCallback(() => setVisit(n => n + 1), []);
  useEffect(() => refreshOnReturn(again), [again]);

  useEffect(() => {
    const active = new AbortController(), options = { ...strict, signal: active.signal };
    void (async () => {
      try {
        const may = await crmCallsAccess(tenantId, projectId, options);
        if (active.signal.aborted) return;
        if (!may.available || !may.canUse) { setAccess(may.available ? 'no' : 'closed'); return; }
        setAccess('yes');
        const page = await crmCallsList(tenantId, projectId, { queue }, options);
        if (!active.signal.aborted) setList({ calls: page.calls });
      } catch (error) {
        if (active.signal.aborted) return;
        // Nothing read before a refusal stays on the screen.
        setList(refused(error) ? 'denied' : 'unavailable');
        setAccess(now => refused(error) ? 'no' : now === 'checking' ? 'failed' : now);
      }
    })();
    return () => active.abort();
  }, [tenantId, projectId, queue, visit]);

  useEffect(() => {
    if (!callId) { setDetail(null); return; }
    const active = new AbortController();
    setDetail(now => (now && typeof now === 'object' && now.roomId === callId ? now : 'loading'));
    crmCallsDetail(tenantId, projectId, callId, { ...strict, signal: active.signal }).then(call => {
      if (!active.signal.aborted) setDetail(call);
    }, () => { if (!active.signal.aborted) setDetail('unavailable'); });
    return () => active.abort();
  }, [tenantId, projectId, callId, visit]);

  const [starting, setStarting] = useState(false);
  const [room, setRoom] = useState<{ title: string; joinUrl: string | null; id: string } | null>(null);
  const call = detail && typeof detail === 'object' && detail.roomId === callId ? detail : null;

  const copy = useCallback(async (link: string) => {
    try { await navigator.clipboard.writeText(link); toast.success('Link copied'); } catch { toast(link, { description: 'Copy this link by hand.', duration: 60_000 }); }
  }, []);
  const enter = async () => {
    if (!room) return null;
    try {
      const { token, serverUrl } = await crmCallsEnter(tenantId, projectId, room.id, strict);
      return { token, serverUrl };
    } catch (error) {
      toast.error(refused(error) ? 'This call cannot be joined.' : 'The call could not be opened. Try again.');
      return null;
    }
  };
  const end = async () => {
    if (!room) return;
    try { await crmCallsEnd(tenantId, projectId, room.id, strict); } catch { toast.error('The link is closed, but the call may still be running. Press End again.'); }
  };

  const free = async (roomId: string) => {
    try {
      const { released } = await crmCallsReleaseSeat(tenantId, projectId, roomId, strict);
      toast.success(released ? 'The link now opens on another device.' : 'The link is already free: it opens on the next device.');
    } catch (error) { toast.error(refused(error) ? 'You may not change this call.' : 'The link could not be freed. Try again.'); }
  };

  const view = useMemo<{ list: CallListState; detail: CallDetailState }>(() => {
    const clock = { now: new Date() };
    return {
      list: typeof list === 'string' ? { state: list } : { state: 'ready', rows: list.calls.map(row => rowView(row, clock)) },
      detail: call ? { state: 'ready', call: detailView(call, clock) } : { state: detail === 'loading' || detail === 'unavailable' ? detail : 'empty' },
    };
  }, [list, detail, call]);

  if (access === 'checking') return <ProjectAccess message="Checking calls…" />;
  if (access === 'closed') return <ProjectAccess message="Calls are not set up here yet." />;
  if (access === 'no') return <ProjectAccess message="You do not have access to calls in this project." />;
  if (access === 'failed') return <ProjectAccess message="Calls could not be loaded." retry={again} />;
  if (room) {
    return <StaffCall brand={brand} title={room.title} enter={enter} onEnd={() => void end()}
      onCopyLink={room.joinUrl ? () => void copy(room.joinUrl!) : undefined} onFreeSeat={() => void free(room.id)} onExit={() => { setRoom(null); again(); }} />;
  }
  return (
    <>
      <CallsDesk counts={unknown} queue={queue} list={view.list} detail={view.detail} selectedId={callId}
        phoneView={callId ? 'call' : 'list'} onSelect={id => navigate(crmPaths.call(projectId, id), { scroll: false })}
        onBack={() => callId ? navigate(crmPaths.callsQueue(projectId, queue), { scroll: false }) : openMenu()}
        onNewCall={() => setStarting(true)} onJoin={call ? () => setRoom({ id: call.roomId, title: detailView(call, { now: new Date() }).title, joinUrl: call.joinUrl }) : undefined}
        onCopyLink={call?.joinUrl ? () => void copy(call.joinUrl!) : undefined}
        onFreeSeat={call ? () => void free(call.roomId) : undefined}
        onOpenPerson={id => navigate(crmPaths.person(projectId, id))} />
      {starting ? <StartCall tenantId={tenantId} projectId={projectId} onCancel={() => setStarting(false)} onStarted={(id, link) => {
        setStarting(false);
        void copy(link);
        navigate(crmPaths.call(projectId, id), { scroll: false });
        again();
      }} /> : null}
    </>
  );
}

function StartCall({ tenantId, projectId, onCancel, onStarted }: {
  tenantId: string; projectId: string; onCancel: () => void; onStarted: (id: string, link: string) => void;
}) {
  const [title, setTitle] = useState('');
  const [search, setSearch] = useState('');
  const [chosen, setChosen] = useState<NewCallPerson | null>(null);
  const [people, setPeople] = useState<NewCallPeople>({ state: 'loading' });
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<string>();
  const sent = useRef(false);
  useEffect(() => {
    const active = new AbortController(), options = { ...strict, signal: active.signal }, words = search.trim();
    setPeople({ state: 'loading' });
    const wait = setTimeout(() => {
      (words ? crmDirectorySearch(tenantId, projectId, 'contact', { search: words, after: null }, options) : crmDirectoryList(tenantId, projectId, 'contact', undefined, options))
        .then(page => { if (!active.signal.aborted) setPeople({ state: 'ready', rows: page.records.slice(0, 25).map(row => ({ id: row.id, name: row.name })) }); },
          () => { if (!active.signal.aborted) setPeople({ state: 'unavailable' }); });
    }, words ? 250 : 0);
    return () => { clearTimeout(wait); active.abort(); };
  }, [tenantId, projectId, search]);
  const start = async () => {
    if (!chosen || sent.current) return;
    sent.current = true;
    setPending(true);
    setProblem(undefined);
    try {
      const made = await crmCallsStart(tenantId, projectId, { title: title.trim(), contactId: chosen.id, recorded: false }, strict);
      onStarted(made.roomId, made.joinUrl);
    } catch (error) {
      setProblem(codeOf(error) === 409 ? 'This person asked not to be contacted, or nobody has said yet whether they may be.' : refused(error) ? 'You may not start a call with this person.' : 'The link could not be made. Try again.');
      sent.current = false;
      setPending(false);
    }
  };
  return <NewCallDialog title={title} search={search} people={people} chosen={chosen} pending={pending} problem={problem} onTitle={setTitle} onSearch={setSearch}
    onChoose={setChosen} onCancel={onCancel} onStart={() => void start()} />;
}

export function SignedInCalls({ tenantId: fixedTenantId, projectId, resolveScope, brand }: {
  tenantId: string | null; projectId: string; resolveScope: boolean; brand: string;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const { tenantId, checking, failed, denied, retry } = useWorkspaceScope(fixedTenantId, resolveScope, projectId);
  const params = useWorkspaceSearch();
  const asked = params.get('queue') as CallQueue | null, id = params.get('call');
  const queue = asked && queues.includes(asked) ? asked : 'live';
  if (!isAuthenticated || !principalId) return <p role="status">No workspace available.</p>;
  if (!tenantId) return <WorkspaceAccess checking={checking} failed={failed} denied={denied} retry={retry} />;
  return <Calls key={JSON.stringify([tenantId, principalId, sessionVersion, projectId, queue])} tenantId={tenantId} projectId={projectId} brand={brand} queue={queue}
    callId={isCrmUuid(id) ? id : null} />;
}
