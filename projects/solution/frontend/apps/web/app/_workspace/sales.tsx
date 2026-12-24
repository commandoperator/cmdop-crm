'use client';

/** The five independently reviewed Sales GETs, and a person's mark on a lead and its way to a deal, where they are switched on. */
import { useNavigate } from '@djangocfg/ui-core/hooks';
import { WorkspaceAccess } from './project-access';
import { useWorkspaceScope } from './workspace-scope';
import { useSession } from '@djangocfg/api/auth';
import { useQueryClient, type QueryClient } from '@tanstack/react-query';
import { Link } from '@djangocfg/ui-core';
import { crmPaths } from '../_lib/routes.ts';
import {
  SalesCommandReview, SalesDesk, LeadsDesk, defaultLeadStatuses, leadStatusLabel,
  type LeadConvert, type LeadConvertPlan, type LeadConvertState, type LeadMark,
  type DealListState, type LeadDetailState, type LeadListState, type DealDetailState, type DealDetail as V2DealDetail,
  type SalesFilter, type SalesLeadRecordState,
} from '@reforms-crm/ui';
import { useCallback, useEffect, useRef, useState } from 'react';

import { crmSalesLeadAttach, crmSalesLeadConvert, crmSalesLeadUnconvert } from '../_lib/api/generated/endpoints/crm/crm';
import { LeadPage } from '../_lib/api/generated/models/leadPage.zod';
import { Board } from '../_lib/api/generated/models/board.zod';
import type { DealDetail } from '../_lib/api/generated/models/dealDetail.zod';
type DealDetailRead = DealDetail;
import type { SalesAccess } from '../_lib/api/generated/models/salesAccess.zod';
import {
  crmReviewedSalesLeads, crmReviewedSalesLead, crmReviewedSalesBoard, crmReviewedSalesDeal,
  crmReviewedSalesAccess, crmMarkLead,
} from '../_lib/gateway/browser-reads';
import { guardedSalesRead, salesDenied, type SalesScope } from './sales-session';
import type { SalesReadOptions } from './sales-read-guard';
import { readSalesListCached, purgeSalesScope } from '../_lib/gateway/sales-query-cache.mjs';
import { prepareReadOnlyStageReview, selectedStageChoices } from './sales-review-preview';
import { usePublishOpenRecord } from '../_lib/open-record.ts';
import { useDealMoves } from './deal-moves';
import { useNotes } from './notes';
import { factLabel, plainWords, replyLinks, wantedChannel } from './lead-reply';
import { useWorkspaceHost } from './workspace-host';
import { useOpenMenu, useReportNavCollection, useWorkspacePlace } from './workspace-nav';

type LoadState<T> = { state: 'loading' | 'denied' | 'unavailable' } | { state: 'ready'; value: T };
type Scope = SalesScope;
type SalesCollectionScope = SalesScope & { sessionVersion: number | null };

function cacheEligible(scope: SalesCollectionScope): scope is SalesScope & { sessionVersion: number } {
  return typeof scope.sessionVersion === 'number' &&
    Number.isSafeInteger(scope.sessionVersion) && scope.sessionVersion > 0;
}

/** Known native grant/actor refusal errors must clear the visible current
 * Leads list too, not merely the backing QueryClient cache. A record-local
 * 404/transient error stays an unavailable selected record, not a fake
 * project-wide permission revocation.
 */
function salesScopeRefused(error: unknown): boolean {
  return salesDenied(error) || (error instanceof Error && [
    'Sales read not permitted', 'Sales grant changed during read',
    'Workspace grant changed during read', 'Sales viewer or workspace changed',
  ].includes(error.message));
}

/**
 * Every return to an admitted Leads/Pipeline route rechecks CURRENT native
 * workspace actor + Sales read grant before and after the first-page query,
 * including cache hits. The SAME guard's pre-read receipt provides the exact
 * 64-hex accessRevision, without a redundant fifth network GET. Any privilege
 * change invalidates that generation before a warm list is shown.
 * No cache is used before a validated auth session epoch is available.
 */
async function guardedSalesCollection<T>(queryClient: QueryClient, scope: SalesCollectionScope,
  signal: AbortSignal, kind: 'leads' | 'board', filter: SalesFilter | string | undefined,
  fetch: (options: SalesReadOptions) => Promise<T>, parse: (raw: T) => T,
  refresh = false): Promise<T> {
  return guardedSalesRead(scope, signal, async (options, { accessRevision }) => {
    if (!cacheEligible(scope)) return fetch(options);
    return readSalesListCached(queryClient, scope, kind, filter, accessRevision,
      (querySignal: AbortSignal) => fetch({ ...options, signal: querySignal }), parse, { refresh });
  });
}

function SalesNavigation({ projectId }: { projectId: string }) {
  return (
    <nav aria-label="Sales pages" className="py-2">
      <Link prefetch={false} href={crmPaths.inbox(projectId)}>Back to inbox</Link>{' · '}
      <Link prefetch={false} href={crmPaths.salesLeads(projectId)}>Leads</Link>{' · '}
      <Link prefetch={false} href={crmPaths.salesPipeline(projectId)}>Pipeline</Link>
    </nav>
  );
}

/** `retry` starts over in sight; `renew` reads again behind what is shown and takes it away only on a refusal. */
type Attempt = { n: number; quiet: boolean };
function useAttempt() {
  const [attempt, setAttempt] = useState<Attempt>({ n: 0, quiet: false });
  const again = useCallback((quiet: boolean) => setAttempt(old => ({ n: old.n + 1, quiet })), []);
  return { attempt, again };
}
/** True only for the run a quiet attempt itself started, not for a later change of filter or pipeline. */
function useQuiet() {
  const seen = useRef<Attempt | null>(null);
  return useCallback((attempt: Attempt) => {
    const quiet = attempt.quiet && seen.current !== attempt;
    seen.current = attempt;
    return quiet;
  }, []);
}
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right);

function useSalesReload(refresh: () => void) {
  // Kept local to its owner component; reload checks actual current grants.
  useEffect(() => {
    const restore = (event: PageTransitionEvent) => { if (event.persisted) refresh(); };
    window.addEventListener('focus', refresh);
    window.addEventListener('pageshow', restore);
    return () => {
      window.removeEventListener('focus', refresh);
      window.removeEventListener('pageshow', restore);
    };
  }, [refresh]);
}

/** Every displayed first page has a newly authorized current user/grant. */
function LeadReadPage({ marks = false, converts = false, ...scope }: SalesCollectionScope & { marks?: boolean; converts?: boolean }) {
  const host = useWorkspaceHost();
  const { tenantId, projectId } = scope;
  const queryClient = useQueryClient();
  const { navigate } = useNavigate();
  const openMenu = useOpenMenu();
  const [phoneView, setPhoneView] = useState<'queues' | 'list' | 'detail'>('list');

  const [filter, setFilter] = useState<SalesFilter>('all');
  // "No answer for 24 hours": the new leads, less those that arrived within a day. Pages load newest first.
  const [waiting, setWaiting] = useState(false);
  const [canMark, setCanMark] = useState(false);
  const [mark, setMark] = useState<{ id: string; state: LeadConvertState } | null>(null);
  const [marked, setMarked] = useState<{ id: string; name: string; version: number; status: LeadMark; before: string } | null>(null);
  // One command per lead, version and word until its outcome is known: a second click repeats it, never adds one.
  const command = useRef<{ key: string; id: string } | null>(null);
  const [convert, setConvert] = useState<{ id: string; state: LeadConvertState } | null>(null);
  const [added, setAdded] = useState<{ id: string; name: string; version: number; joined: boolean; undo?: 'pending' | string } | null>(null);
  const { attempt, again } = useAttempt();
  const quietly = useQuiet();
  const [list, setList] = useState<LoadState<LeadPage>>({ state: 'loading' });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [record, setRecord] = useState<SalesLeadRecordState | null>(null);
  usePublishOpenRecord(projectId, 'lead', record?.state === 'ready' ? record.detail.lead.id : null);
  const more = useRef<AbortController | null>(null);
  // The inquiry to show again after its own mark reloaded the list.
  const reopen = useRef<string | null>(null);
  const retry = () => { setList({ state: 'loading' }); setSelectedId(null); setRecord(null); again(false); };
  // The single BaseApp QueryClient is scoped by actor/session/project/revision;
  // route and window focus still make fresh Django authority calls.
  useSalesReload(useCallback(() => again(true), [again]));

  useEffect(() => {
    const active = new AbortController();
    more.current?.abort();
    const quiet = quietly(attempt);
    const kept = (old: LoadState<LeadPage>) => quiet && old.state === 'ready';
    setList(old => kept(old) ? old : { state: 'loading' });
    if (!quiet) { setSelectedId(null); setRecord(null); }
    const status = filter === 'all' ? undefined : filter;
    void guardedSalesCollection(queryClient, scope, active.signal, 'leads', filter,
      options => crmReviewedSalesLeads(tenantId, projectId,
        { ...(status ? { status } : {}), limit: 50 }, options),
      value => LeadPage.parse(value), attempt.n > 0,
    ).then(value => {
      if (active.signal.aborted) return;
      // More pages opened by hand stay as they are until the list is started over.
      setList(old => old.state === 'ready' && quiet && (old.value.leads.length > 50 || same(old.value, value)) ? old : { state: 'ready', value });
      const open = reopen.current;
      reopen.current = null;
      if (!open) return;
      if (value.leads.some(lead => lead.id === open && (!waiting || waitsOverADay(lead)))) setSelectedId(open);
      else setPhoneView('list');
    }).catch(async error => {
      if (active.signal.aborted || (quiet && !salesScopeRefused(error))) return;
      // Current grant/receipt failure must not leave an old private first page
      // available to a future reader with the same project selection.
      if (cacheEligible(scope)) await purgeSalesScope(queryClient, scope);
      if (!active.signal.aborted) setList({ state: salesScopeRefused(error) ? 'denied' : 'unavailable' });
    });
    return () => { active.abort(); more.current?.abort(); };
  }, [tenantId, projectId, scope.principalId, scope.sessionVersion, filter, attempt, queryClient]);

  useEffect(() => {
    if (!selectedId || list.state !== 'ready' || !list.value.leads.some(x => x.id === selectedId)) {
      setRecord(null);
      return;
    }
    const active = new AbortController();
    setRecord(old => old?.state === 'ready' && old.detail.lead.id === selectedId ? old : { state: 'loading' });
    void guardedSalesRead(scope, active.signal, options =>
      crmReviewedSalesLead(tenantId, projectId, selectedId, options),
    ).then(detail => {
      if (!active.signal.aborted) setRecord(old => detail.lead.id !== selectedId ? { state: 'unavailable' }
        // What somebody else changed meanwhile must meet a conflict in Django, not slip under an open form with a fresh version.
        : old?.state === 'ready' && (same(old.detail, detail) || old.detail.lead.version !== detail.lead.version) ? old : { state: 'ready', detail });
    }).catch(async error => {
      if (active.signal.aborted) return;
      if (cacheEligible(scope)) await purgeSalesScope(queryClient, scope);
      if (!active.signal.aborted) {
        setRecord({ state: 'unavailable' });
        // A selected-record current actor/grant failure cannot retain old
        // list rows (even when the native guard returned a generic refusal).
        if (salesScopeRefused(error)) { setSelectedId(null); setList({ state: 'denied' }); }
      }
    });
    return () => active.abort();
  }, [tenantId, projectId, scope.principalId, scope.sessionVersion, selectedId,
      list.state === 'ready' ? list.value : null, queryClient]);

  useEffect(() => {
    if (!marks) return setCanMark(false);
    const active = new AbortController();
    crmReviewedSalesAccess(tenantId, projectId, { signal: active.signal })
      .then(access => { if (!active.signal.aborted) setCanMark(access.change === true); }).catch(() => undefined);
    return () => active.abort();
  }, [marks, tenantId, projectId, scope.principalId, scope.sessionVersion, attempt]);

  async function markLead(status: LeadMark) {
    if (record?.state !== 'ready') return;
    const { id, version, name, status: before } = record.detail.lead;
    await saveMark({ id, version, name, before }, status, false);
  }

  /** Undo is one more mark, at the version the first one made: somebody's later change is refused, not overwritten. */
  async function saveMark({ id, version, name, before }: { id: string; version: number; name: string; before: string }, status: LeadMark, undo: boolean) {
    if (mark?.state.state === 'pending') return;
    const key = [id, version, status].join(':');
    if (command.current?.key !== key) command.current = { key, id: crypto.randomUUID() };
    setMark({ id, state: { state: 'pending' } });
    try {
      const saved = await crmMarkLead(tenantId, projectId, id, { commandId: command.current.id, expectedVersion: version, status });
      command.current = null;
      setMark(null);
      setAdded(null);
      setMarked(undo ? null : { id, name, version: saved.version, status, before });
    } catch (error) {
      const code = error instanceof Error && 'statusCode' in error ? error.statusCode : null;
      setMark({ id, state: { state: 'failed', message: code === 409 ? 'This inquiry changed. Look at it again before you mark it.'
        : code === 403 ? 'You may not mark this inquiry.' : 'We do not know if the mark was saved. Check the status above.' } });
      setMarked(null);
    }
    // Success, a conflict and an unknown outcome all need Django's current rows.
    if (cacheEligible(scope)) await purgeSalesScope(queryClient, scope);
    if (selectedId === id || undo) reopen.current = id;
    again(false);
  }

  /** One command per lead, version and plan until its outcome is known, as for a mark. */
  function commandFor(...parts: (string | number | null)[]) {
    const key = parts.join(':');
    if (command.current?.key !== key) command.current = { key, id: crypto.randomUUID() };
    return command.current.id;
  }

  async function reload(id: string) {
    if (cacheEligible(scope)) await purgeSalesScope(queryClient, scope);
    reopen.current = id;
    again(false);
  }

  async function addToCrm(plan: LeadConvert) {
    if (record?.state !== 'ready' || convert?.state.state === 'pending') return;
    const { id, version, name } = record.detail.lead;
    const { contact, deal, evidence } = plan;
    const joined = 'link' in deal;
    if (joined && contact === null) return;
    setConvert({ id, state: { state: 'pending' } });
    try {
      let done;
      if ('link' in deal) {
        const body = { expectedVersion: version, contactId: contact!, dealId: deal.link };
        done = await crmSalesLeadAttach(tenantId, projectId, id, { commandId: commandFor('attach', id, JSON.stringify(body)), ...body }, salesWrite);
      } else {
        const body = { expectedVersion: version, contactId: contact, pipeline: deal.pipeline, evidence, followUpOn: followUpDay() };
        done = await crmSalesLeadConvert(tenantId, projectId, id, { commandId: commandFor('convert', id, JSON.stringify(body)), ...body }, salesWrite);
      }
      command.current = null;
      setConvert(null);
      setMarked(null);
      setAdded({ id, name, version: done.version, joined });
    } catch (error) {
      const code = statusCode(error);
      setConvert({ id, state: { state: 'failed', message: code === 409 ? `${joined ? 'this inquiry or that deal' : 'this inquiry'} changed. Look at it again.`
        : code === 400 ? joined ? 'it cannot be linked to that deal.' : 'somebody here may already have this email or phone.' : code === 403 ? 'you may not add people or deals here.'
          : 'we do not know if it was saved. Check the status above.' } });
      // A refusal changed nothing: the plan stays open with what the person wrote.
      if (code === 400 || code === 403) return;
    }
    await reload(id);
  }

  async function takeBack() {
    if (!added || added.undo === 'pending') return;
    const { id, version } = added;
    setAdded({ ...added, undo: 'pending' });
    try {
      await crmSalesLeadUnconvert(tenantId, projectId, id, { commandId: commandFor('unconvert', id, version), expectedVersion: version }, salesWrite);
      command.current = null;
      setAdded(null);
    } catch (error) {
      setAdded({ ...added, undo: statusCode(error) === 409 ? 'not undone, somebody worked on this deal since' : 'we do not know if it was undone' });
    }
    await reload(id);
  }

  function showMore() {
    if (list.state !== 'ready' || !list.value.nextCursor) return;
    const current = list;
    const cursor = current.value.nextCursor;
    if (!cursor) return;
    const status = filter === 'all' ? undefined : filter;
    more.current?.abort();
    const active = new AbortController();
    more.current = active;
    void guardedSalesRead(scope, active.signal, options =>
      crmReviewedSalesLeads(tenantId, projectId, {
        ...(status ? { status } : {}), limit: 50, after: cursor,
      }, options),
    ).then(next => {
      if (active.signal.aborted) return;
      const seen = new Set(current.value.leads.map(x => x.id));
      if (next.leads.some(x => seen.has(x.id)) || next.nextCursor === cursor) {
        setList(now => now === current ? { state: 'unavailable' } : now);
        return;
      }
      setList(now => now === current ? { state: 'ready', value: {
        leads: [...current.value.leads, ...next.leads], nextCursor: next.nextCursor,
      } } : now);
    }).catch(async error => {
      if (active.signal.aborted) return;
      if (cacheEligible(scope)) await purgeSalesScope(queryClient, scope);
      if (!active.signal.aborted) setList(now => now === current
        ? { state: salesScopeRefused(error) ? 'denied' : 'unavailable' } : now);
    });
  }

  const notes = useNotes(tenantId, projectId, 'lead', record?.state === 'ready' ? record.detail.lead.id : null);
  // Leads on the CRM V2 `LeadsDesk`. A mark is offered only with the switch and the person's grant.
  const shown: LeadListState = list.state === 'ready'
    ? { state: 'ready', rows: list.value.leads.filter(lead => !waiting || waitsOverADay(lead)).map(leadRow), hasMore: Boolean(list.value.nextCursor) }
    : { state: list.state };
  const detail: LeadDetailState = record?.state === 'ready'
    ? { state: 'ready', lead: leadView(record.detail) }
    : record ? { state: record.state } : { state: selectedId ? 'loading' : 'empty' };
  return (
    <LeadsDesk
      filter={waiting ? 'waiting' : filter}
      statuses={leadFilters}
      list={shown}
      selectedId={selectedId}
      detail={detail}
      phoneView={phoneView}
      onFilter={next => {
        // The V2 list offers the core statuses; anything else is not a filter the Django read knows.
        if (next !== 'waiting' && !isSalesFilter(next)) return;
        setWaiting(next === 'waiting'); setMark(null); setMarked(null); setConvert(null); setAdded(null);
        setFilter(next === 'waiting' ? 'new' : next as SalesFilter); setSelectedId(null); setRecord(null); setList({ state: 'loading' });
      }}
      onSelect={id => { setMark(null); setConvert(null); setSelectedId(id); setPhoneView('detail'); }}
      onMark={canMark ? status => void markLead(status) : undefined}
      mark={mark && mark.id === selectedId ? mark.state : undefined}
      notes={notes}
      convertPlan={record?.state === 'ready' ? convertPlan(record.detail) : undefined}
      convert={convert && convert.id === selectedId ? convert.state : undefined}
      onConvert={canMark && converts ? plan => void addToCrm(plan) : undefined}
      marked={added ? {
        name: added.name, label: added.undo && added.undo !== 'pending' ? added.undo : added.joined ? 'linked to the open deal' : 'added to the CRM with a deal', undoing: added.undo === 'pending',
        onUndo: !added.undo || added.undo === 'pending' ? () => void takeBack() : undefined,
      } : marked && canMark ? {
        name: marked.name, label: markWords[marked.status] ?? leadStatusLabel[marked.status] ?? marked.status, undoing: mark?.state.state === 'pending',
        onUndo: isMark(marked.before) ? () => void saveMark(marked, marked.before as LeadMark, true) : undefined,
      } : undefined}
      onMore={list.state === 'ready' && list.value.nextCursor ? showMore : undefined}
      onBack={() => {
        if (phoneView === 'detail') { setSelectedId(null); setPhoneView('list'); }
        else openMenu();
      }}
      onOpenPerson={id => navigate(crmPaths.person(projectId, id))}
      onOpenDeal={id => navigate(crmPaths.salesDeal(projectId, id))}
    />
  );
}

const salesWrite = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const statusCode = (error: unknown) => (error instanceof Error && 'statusCode' in error ? error.statusCode : null);

/** Three days from today: an inquiry may be older than that already. */
function followUpDay() {
  const at = new Date();
  at.setDate(at.getDate() + 3);
  return at.toLocaleDateString('sv');
}

/** What Django found for this inquiry, in words. The address of a known person belongs to them, so no second contact is offered. */
function convertPlan(detail: Extract<SalesLeadRecordState, { state: 'ready' }>['detail']): LeadConvertPlan {
  const { match, lead } = detail;
  return {
    match: match && { id: match.contactId, name: match.name, how: `has this ${match.by}${match.present ? '' : ', was removed and comes back'}` },
    matchOnly: match !== null,
    openDeal: match?.openDeal && { id: match.openDeal.id, name: match.openDeal.name || match.name, stage: match.openDeal.stage },
    pipelines: detail.pipelines,
    followUp: `${isoDay(followUpDay())}, in three days`,
    evidence: `Inquiry of ${leadDay.format(new Date(lead.receivedAt))}${lead.form || lead.source ? ` through ${plainWords(lead.form || lead.source)}` : ''}`,
  };
}

// Sales times stay in UTC (sales-text.ts: no inferred business timezone); the list uses Mail's rule on that clock.
const salesFilters: readonly SalesFilter[] = ['all', 'new', 'contacted', 'qualified', 'not_now', 'spam'];
const isSalesFilter = (value: string): value is SalesFilter => (salesFilters as readonly string[]).includes(value);

// The status reads like the button that set it.
const isMark = (value: string) => value === 'new' || value === 'contacted' || value === 'not_now' || value === 'spam';
const markWords: Readonly<Record<string, string>> = { contacted: 'Answered', not_now: 'Not a fit' };
const leadFilters = [...defaultLeadStatuses.map(status => ({ ...status, label: markWords[status.key] ?? status.label })), { key: 'waiting', label: 'No answer for 24 hours', filterable: true }];
function waitsOverADay(lead: { status: string; receivedAt: string }) {
  const at = Date.parse(lead.receivedAt);
  return lead.status === 'new' && Number.isFinite(at) && Date.now() - at > 86_400_000;
}

const leadClock = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' });
const leadDay = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', timeZone: 'UTC' });
const utcDate = (at: Date) => at.toISOString().slice(0, 10);
/** The UTC time for a lead from today (UTC), the date otherwise. */
function leadWhen(iso: string): string {
  const at = new Date(iso);
  if (!Number.isFinite(at.valueOf())) return '';
  return utcDate(at) === utcDate(new Date()) ? leadClock.format(at) : leadDay.format(at);
}
type LeadCard = LeadPage['leads'][number];
const leadOrigin = (lead: Pick<LeadCard, 'form' | 'source'>) => [lead.source, lead.form].filter(Boolean).map(plainWords).join(' · ');
function leadRow(lead: LeadCard) {
  // One card per person: inquiries from one intake address fold under the newest (display only, nothing merged).
  const personKey = (lead.intakeEmail ?? "").trim().toLowerCase() || undefined;
  return { id: lead.id, name: lead.name, status: lead.status, time: leadWhen(lead.receivedAt), source: leadOrigin(lead), personKey };
}
function leadView(detail: Extract<SalesLeadRecordState, { state: 'ready' }>['detail']) {
  const lead = detail.lead;
  const at = new Date(lead.receivedAt);
  const received = Number.isFinite(at.valueOf()) ? `${leadDay.format(at)}, ${leadClock.format(at)} UTC` : '';
  const facts = [
    ['Email', lead.intakeEmail],
    ['Phone', detail.intakePhone],
    ['Company', detail.intakeCompany],
    ['Next step', detail.nextStepOn ? isoDay(detail.nextStepOn) : ''],
    ['Ads consent', detail.adConsent === null ? '' : detail.adConsent ? 'Yes' : 'No'],
    ...Object.entries(detail.details).map(([key, value]) => [factLabel(key), value]),
  ].filter(([, value]) => value).map(([label, value]) => ({ label: label!, value: value! }));
  return {
    id: lead.id, name: lead.name, status: lead.status,
    received: [received, leadOrigin(lead)].filter(Boolean).join(' · '),
    doNotContact: detail.doNotContact,
    reply: detail.doNotContact ? [] : replyLinks(detail, lead.intakeEmail, plainWords(lead.form || lead.source)),
    wants: wantedChannel(detail),
    prepared: !detail.doNotContact && detail.replyText.trim() ? { subject: detail.replySubject, text: detail.replyText,
      by: [detail.replyAuthor, detail.replyPreparedAt ? leadDay.format(new Date(detail.replyPreparedAt)) : ''].filter(Boolean).join(' · ') } : undefined,
    facts, message: detail.message, contactId: lead.contactId, dealId: lead.dealId,
  };
}

// Pipeline on the CRM V2 `SalesDesk`: stages and deals from the board, the selected deal from
// its own guarded read. Read only: no stage move here; the full deal page keeps the reviewed preview.
const pipelineDay = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short' });
const isoDay = (iso: string) => pipelineDay.format(new Date(`${iso.slice(0, 10)}T12:00:00`));
const todayIso = () => new Date().toLocaleDateString('sv');

function boardList(board: Board): DealListState {
  const today = todayIso();
  return {
    state: 'ready',
    pipeline: board.pipelines.find(p => p.name === board.pipeline)?.key ?? board.pipeline,
    pipelines: board.pipelines,
    stages: board.stages.map(stage => ({
      key: stage.key, name: stage.name, count: stage.count,
      // Without money: weight from the deployment's pipeline configuration, budgets counted by Django.
      forecast: { open: stage.outcome === 'open', weight: stage.weight, withBudget: stage.withBudget },
      deals: stage.deals.map(deal => ({
        id: deal.id,
        name: deal.name,
        people: deal.budgetBand || undefined,
        next: deal.nextFollowUpOn ? `Follow up ${isoDay(deal.nextFollowUpOn)}` : undefined,
        overdue: Boolean(deal.nextFollowUpOn && deal.nextFollowUpOn < today && stage.outcome === 'open'),
      })),
    })),
  };
}

/**
 * An address inside Sales names its pipeline when the board lists more than one, so the sidebar marks the right
 * one and Back returns to it. Only a key the board itself listed; one pipeline keeps the bare address.
 */
function withPipeline(href: string, board: Board | null, key: string | null | undefined) {
  if (!board || board.pipelines.length < 2 || !key || !board.pipelines.some(item => item.key === key)) return href;
  return `${href}?pipeline=${encodeURIComponent(key)}`;
}

function dealView(detail: DealDetailRead, board: Board | null, projectId: string): V2DealDetail {
  const names = new Map((board?.stages ?? []).map(stage => [stage.key, stage.name]));
  const name = (key: string | null) => key ? names.get(key) ?? key : 'Start';
  const deal = detail.deal;
  const facts = [
    ['Budget', deal.budgetBand],
    ['Close probability', deal.closeProbability == null ? '' : `${deal.closeProbability}%`],
    ['Next step', detail.nextStep],
    ['Follow up', deal.nextFollowUpOn ? isoDay(deal.nextFollowUpOn) : ''],
    ['Closing', detail.closingOn ? isoDay(detail.closingOn) : ''],
    ['Area', detail.area],
    ['Product', detail.product.join(', ')],
  ].filter(([, value]) => value).map(([label, value]) => ({ label: label!, value: value! }));
  return {
    id: deal.id,
    name: deal.name,
    path: board ? board.stages.map(stage => ({ key: stage.key, name: stage.name, outcome: stage.outcome })) : [{ key: deal.stage, name: name(deal.stage) }],
    current: deal.stage,
    facts,
    people: detail.participants.map(person => ({ id: person.contactId, name: person.name, role: person.role })),
    // Newest first, as the list says.
    history: [...detail.history].sort((a, b) => b.id - a.id).map(event => ({
      id: String(event.id),
      text: `${name(event.fromStage)} → ${name(event.toStage)}${event.evidence ? ` · ${event.evidence}` : ''}`,
      when: isoDay(event.at),
    })),
    fullHref: withPipeline(crmPaths.salesDeal(projectId, deal.id), board, detail.pipeline),
  };
}

function PipelineReadPage({ moves: movable = false, ...scope }: SalesCollectionScope & { moves?: boolean }) {
  const host = useWorkspaceHost();
  const queryClient = useQueryClient();
  const { navigate } = useNavigate();
  const openMenu = useOpenMenu();
  const reportCollection = useReportNavCollection();
  // The sidebar place (`pipeline.<key>`, from `?pipeline=<key>` once the pipelines are reported) picks a
  // pipeline the first board listed; the address is parsed in one place only (the navigation provider).
  const place = useWorkspacePlace();
  const asked = place?.area === 'sales' && place.view.startsWith('pipeline.') ? place.view.slice('pipeline.'.length) : null;

  const { attempt, again } = useAttempt();
  const quietly = useQuiet();
  const [state, setState] = useState<LoadState<Board>>({ state: 'loading' });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ state: 'ready'; read: DealDetailRead; changed?: boolean } | Exclude<DealDetailState, { state: 'ready' }>>({ state: 'empty' });
  const [phoneView, setPhoneView] = useState<'queues' | 'list' | 'detail'>('list');
  const retry = () => { setState({ state: 'loading' }); again(false); };
  useSalesReload(useCallback(() => again(true), [again]));
  useEffect(() => {
    const active = new AbortController();
    const quiet = quietly(attempt);
    setState(old => quiet && old.state === 'ready' ? old : { state: 'loading' });
    const read = (pipeline?: string) => guardedSalesCollection(queryClient, scope, active.signal, 'board', pipeline,
      options => crmReviewedSalesBoard(scope.tenantId, scope.projectId, options, pipeline),
      value => Board.parse(value), attempt.n > 0);
    void (async () => {
      // The first board names the pipelines; only a key it listed is ever sent, so an address never guesses one.
      const first = await read();
      const known = asked !== null && asked !== first.pipeline && first.pipelines.some(item => item.key === asked);
      return known ? read(asked) : first;
    })().then(board => {
      if (active.signal.aborted) return;
      reportCollection('sales.pipelines', board.pipelines.map(item => ({ id: item.key, word: item.name })));
      setState(old => old.state === 'ready' && same(old.value, board) ? old : { state: 'ready', value: board });
    }).catch(async error => {
      if (active.signal.aborted || (quiet && !salesScopeRefused(error))) return;
      if (cacheEligible(scope)) await purgeSalesScope(queryClient, scope);
      if (!active.signal.aborted) setState({ state: salesScopeRefused(error) ? 'denied' : 'unavailable' });
    });
    return () => active.abort();
  }, [scope.tenantId, scope.projectId, scope.principalId, scope.sessionVersion, attempt, asked, queryClient, reportCollection]);

  const board = state.state === 'ready' ? state.value : null;
  useEffect(() => {
    if (!selectedId || !board?.stages.some(stage => stage.deals.some(deal => deal.id === selectedId))) {
      setDetail({ state: 'empty' });
      return;
    }
    const active = new AbortController();
    setDetail(old => old.state === 'ready' && old.read.deal.id === selectedId ? old : { state: 'loading' });
    void guardedSalesRead(scope, active.signal, options =>
      crmReviewedSalesDeal(scope.tenantId, scope.projectId, selectedId, options),
    ).then(read => {
      if (!active.signal.aborted) setDetail(old => read.deal.id !== selectedId ? { state: 'unavailable' }
        : old.state !== 'ready' || same(old.read, read) ? { state: 'ready', read }
        // A form may be open on it. It keeps the version it was opened with and says that the deal changed.
        : old.read.deal.version !== read.deal.version ? { ...old, changed: true } : { state: 'ready', read });
    }).catch(async error => {
      if (active.signal.aborted) return;
      if (salesScopeRefused(error)) {
        if (cacheEligible(scope)) await purgeSalesScope(queryClient, scope);
        if (!active.signal.aborted) { setSelectedId(null); setState({ state: 'denied' }); }
      } else setDetail({ state: 'unavailable' });
    });
    return () => active.abort();
  }, [scope.tenantId, scope.projectId, scope.principalId, scope.sessionVersion, selectedId, board, queryClient]);

  const list: DealListState = board ? boardList(board) : { state: state.state as 'loading' | 'denied' | 'unavailable' };
  const moves = useDealMoves({ enabled: movable, scope, sessionVersion: scope.sessionVersion, deal: detail.state === 'ready' ? detail.read : null, changed: detail.state === 'ready' && detail.changed === true,
    board, today: todayIso(), reload: retry });
  const notes = useNotes(scope.tenantId, scope.projectId, 'deal', detail.state === 'ready' ? detail.read.deal.id : null);
  return (
    <SalesDesk
      {...moves.desk}
      notes={notes}
      list={list}
      selectedId={selectedId}
      detail={detail.state === 'ready' ? moves.detail(dealView(detail.read, board, scope.projectId)) : detail}
      phoneView={phoneView}
      onSelect={id => { setSelectedId(id); setPhoneView('detail'); }}
      onBack={() => {
        if (phoneView === 'detail') { setSelectedId(null); setPhoneView('list'); }
        else openMenu();
      }}
      onOpenPerson={id => navigate(crmPaths.person(scope.projectId, id))}
    />
  );
}

type DealReviewLoadState =
  | { state: 'loading' | 'denied' | 'unavailable' }
  | { state: 'ready'; detail: DealDetail; grant: SalesAccess | null; board: Board | null; changed?: boolean };

/**
 * The real signed-in Deal page: the original read-only GET journey survives
 * unchanged with reviewPreviewEnabled=false. In one explicitly admitted
 * nonproduction stage, three current reviewed Django GETs may compose a
 * local *preview only* of an open-to-open stage change. The real commands
 * (deal-moves.ts) come only with the deployment's switch and the person's grant.
 */
function DealReadPage({ dealId, reviewPreviewEnabled, sessionVersion, moves: movable = false, ...scope }: Scope & {
  dealId: string; moves?: boolean; reviewPreviewEnabled: boolean; sessionVersion: string;
}) {
  const host = useWorkspaceHost();
  const queryClient = useQueryClient();
  const { navigate } = useNavigate();
  const reportCollection = useReportNavCollection();
  const place = useWorkspacePlace();
  // The pipeline beside the deal: the same cached, guarded Board GET as the Pipeline page, for the deal's own pipeline
  //. A failed or denied board read only empties the list; it never takes the already admitted Deal read away.
  const [list, setList] = useState<LoadState<Board>>({ state: 'loading' });

  const { attempt, again } = useAttempt();
  const quietly = useQuiet();
  const quietlyDeal = useQuiet();
  const [state, setState] = useState<DealReviewLoadState>({ state: 'loading' });
  const [mode, setMode] = useState<'record' | 'review'>('record');
  const [stageTo, setStageTo] = useState<string | null>(null);
  const [evidence, setEvidence] = useState('');
  const retry = () => {
    setMode('record'); setStageTo(null); setEvidence('');
    setState({ state: 'loading' }); again(false);
  };
  useSalesReload(useCallback(() => again(true), [again]));
  // The deal's own pipeline once its read is in; until then the one the address names.
  const asked = place?.area === 'sales' && place.view.startsWith('pipeline.') ? place.view.slice('pipeline.'.length) : null;
  const wanted = state.state === 'ready' ? state.detail.pipeline : asked;
  useEffect(() => {
    const active = new AbortController();
    const quiet = quietly(attempt);
    const collection: SalesCollectionScope = { ...scope, sessionVersion: cacheSession(sessionVersion) };
    const read = (pipeline?: string) => guardedSalesCollection(queryClient, collection, active.signal, 'board', pipeline,
      options => crmReviewedSalesBoard(scope.tenantId, scope.projectId, options, pipeline),
      value => Board.parse(value), attempt.n > 0);
    void (async () => {
      // Only a key the first board listed is ever sent (an unknown one would read as lost access).
      const first = await read();
      const known = wanted !== null && wanted !== first.pipeline && first.pipelines.some(item => item.key === wanted);
      return known ? read(wanted) : first;
    })().then(board => {
      if (active.signal.aborted) return;
      reportCollection('sales.pipelines', board.pipelines.map(item => ({ id: item.key, word: item.name })));
      setList(old => old.state === 'ready' && same(old.value, board) ? old : { state: 'ready', value: board });
    }).catch(async error => {
      if (active.signal.aborted || (quiet && !salesScopeRefused(error))) return;
      if (cacheEligible(collection)) await purgeSalesScope(queryClient, collection);
      if (!active.signal.aborted) setList({ state: salesScopeRefused(error) ? 'denied' : 'unavailable' });
    });
    return () => active.abort();
  }, [scope.tenantId, scope.projectId, scope.principalId, sessionVersion, attempt, wanted, queryClient, reportCollection]);
  // An address naming another pipeline than the deal's (a bare link from a lead) is corrected in place, so the sidebar
  // marks the deal's pipeline. No history entry: Back still leaves the deal.
  const listed = list.state === 'ready' ? list.value : null;
  useEffect(() => {
    if (state.state !== 'ready' || !listed || asked === state.detail.pipeline) return;
    const href = withPipeline(crmPaths.salesDeal(scope.projectId, dealId), listed, state.detail.pipeline);
    if (href.includes('?')) navigate(href, { replace: true });
  }, [state, listed, asked, scope.projectId, dealId, navigate]);
  useEffect(() => {
    const active = new AbortController();
    const quiet = quietlyDeal(attempt);
    if (!quiet) {
      setState({ state: 'loading' });
      setMode('record'); setStageTo(null); setEvidence('');
    }
    void guardedSalesRead(scope, active.signal, async options => {
      const detail = await crmReviewedSalesDeal(scope.tenantId, scope.projectId, dealId, options);
      // Only exact feature admission adds reads. An unavailable optional
      // Board/Grant never takes the already admitted Deal GET away.
      let grant: SalesAccess | null = null;
      let board: Board | null = null;
      if (reviewPreviewEnabled) {
        try {
          grant = await crmReviewedSalesAccess(scope.tenantId, scope.projectId, options);
          if (grant.read === true && grant.change === true) {
            board = await crmReviewedSalesBoard(scope.tenantId, scope.projectId, options);
          }
        } catch {
          grant = null; board = null;
        }
      }
      return { detail, grant, board };
    }).then(value => {
      const next = { state: 'ready' as const, ...value };
      if (!active.signal.aborted) setState(old => value.detail.deal.id !== dealId ? { state: 'unavailable' } : old.state !== 'ready' || same(old, next) ? next
        : old.detail.deal.version !== next.detail.deal.version ? { ...old, changed: true } : next);
    }).catch(error => {
      if (!active.signal.aborted && !(quiet && !salesDenied(error))) setState({ state: salesDenied(error) ? 'denied' : 'unavailable' });
    });
    return () => active.abort();
  }, [scope.tenantId, scope.projectId, scope.principalId, sessionVersion, dealId, reviewPreviewEnabled, attempt]);

  const choices = state.state === 'ready' && state.board && state.grant?.read && state.grant.change
    ? selectedStageChoices(state.detail, state.board) : null;
  const previewAllowed = reviewPreviewEnabled && choices !== null &&
    state.state === 'ready' && state.grant?.read === true && state.grant.change === true;
  const moves = useDealMoves({ enabled: movable, scope, sessionVersion: cacheSession(sessionVersion),
    deal: state.state === 'ready' ? state.detail : null, changed: state.state === 'ready' && state.changed === true, board: list.state === 'ready' ? list.value : null, today: todayIso(), reload: retry });
  const notes = useNotes(scope.tenantId, scope.projectId, 'deal', state.state === 'ready' ? state.detail.deal.id : null);
  // Of the preview: final-stage authorization remains separately held even if the current
  // Django grant reports final:true. The UI never offers a final transition (`moveTargets` holds open stages only).

  if (previewAllowed && state.state === 'ready' && mode === 'review') {
    const prepared = prepareReadOnlyStageReview({
      scope, sessionVersion, isAuthenticated: true,
      access: state.grant!, deal: state.detail, board: state.board!,
      to: stageTo ?? '', evidence,
    });
    return (
      <>
        <SalesNavigation projectId={scope.projectId} />
        <SalesCommandReview
          review={prepared.state === 'ready' ? prepared.review : {
            state: prepared.state === 'denied' ? 'denied' :
              prepared.state === 'conflict' ? 'conflict' : 'not_admitted',
          }}
          onBack={() => setMode('record')} onRefresh={retry}
          // NO onRequestSubmit: this is a signed-in, source-backed PREVIEW,
          // not an approved actual human write operation.
        />
      </>
    );
  }

  // The deal on the CRM V2 `SalesDesk`: the pipeline on the left with this deal selected.
  // "Move to …" exists only where the stage-review preview is admitted, and opens that preview, never a write.
  const board = list.state === 'ready' ? list.value : null;
  const detail: DealDetailState = state.state === 'ready'
    ? moves.detail({ ...dealView(state.detail, board ?? state.board, scope.projectId), fullHref: undefined })
    : { state: state.state };
  return (
    <SalesDesk
      list={board ? boardList(board) : { state: list.state as 'loading' | 'denied' | 'unavailable' }}
      selectedId={dealId}
      detail={detail}
      phoneView="detail"
      onSelect={id => { if (id !== dealId) navigate(withPipeline(crmPaths.salesDeal(scope.projectId, id), board, board?.pipeline)); }}
      onBack={() => navigate(withPipeline(crmPaths.salesPipeline(scope.projectId), board, board?.pipeline))}
      onOpenPerson={id => navigate(crmPaths.person(scope.projectId, id))}
      // The V2 form takes the stage and one evidence line; the host offers only the open stages its
      // preview admits (no final stage), then shows the review of that move, never a write.
      moveTargets={choices ? choices.available.map(stage => stage.key) : undefined}
      onMove={previewAllowed ? move => {
        if (move.confirmFinal || !choices!.available.some(stage => stage.key === move.stage)) return;
        const prepared = prepareReadOnlyStageReview({
          scope, sessionVersion, isAuthenticated: true,
          access: state.grant!, deal: state.detail, board: state.board!,
          to: move.stage, evidence: move.evidence,
        });
        if (prepared.state !== 'ready') { retry(); return; }
        setStageTo(move.stage); setEvidence(move.evidence); setMode('review');
      } : undefined}
      // Where the deployment and the person's grant allow it, the real commands replace the preview.
      {...moves.desk}
      notes={notes}
    />
  );
}

const cacheSession = (version: string) => {
  const value = Number(version);
  return version && Number.isSafeInteger(value) && value > 0 ? value : null;
};

/** A changed login/session fully remounts and destroys every earlier row. */
function SignedInSales({ tenantId: fixedTenantId, resolveScope = false, projectId, dealId, page, reviewPreviewEnabled = false, marks = false, converts = false, moves = false }: {
  moves?: boolean;
  marks?: boolean;
  converts?: boolean;
  tenantId: string | null; resolveScope?: boolean; projectId: string; dealId?: string; page: 'leads' | 'pipeline' | 'deal';
  reviewPreviewEnabled?: boolean;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  // One organization for the deployment, or the opened project's own. Django checks the person's grant in it again on every read.
  const { tenantId, checking, failed, denied, retry } = useWorkspaceScope(fixedTenantId, resolveScope, projectId);
  if (!isAuthenticated || !principalId || (!tenantId && !resolveScope)) return <p role="status">No workspace available.</p>;
  if (!tenantId) return <WorkspaceAccess checking={checking} failed={failed} denied={denied} retry={retry} />;
  const scope: Scope = { tenantId, projectId, principalId };
  const key = JSON.stringify([tenantId, projectId, principalId, sessionVersion, page, dealId, reviewPreviewEnabled]);
  // Auth SDK may report an incomplete session epoch during login/refresh.
  // In that state the guarded read still works, but cannot publish into cache.
  const cacheEpoch = typeof sessionVersion === 'number' &&
    Number.isSafeInteger(sessionVersion) && sessionVersion > 0 ? sessionVersion : null;
  if (page === 'leads') return <LeadReadPage key={key} {...scope} sessionVersion={cacheEpoch} marks={marks} converts={converts} />;
  if (page === 'pipeline') return <PipelineReadPage key={key} {...scope} sessionVersion={cacheEpoch} moves={moves} />;
  if (!dealId) return <p role="status">Deal unavailable.</p>;
  return <DealReadPage key={key} {...scope} dealId={dealId} moves={moves}
    reviewPreviewEnabled={reviewPreviewEnabled}
    sessionVersion={sessionVersion == null ? '' : String(sessionVersion)} />;
}

type SalesEntry = { tenantId: string | null; resolveScope?: boolean; projectId: string };
export const SignedInSalesLeads = (props: SalesEntry & { marks?: boolean; converts?: boolean }) => <SignedInSales {...props} page="leads" />;
export const SignedInSalesPipeline = (props: SalesEntry & { moves?: boolean }) => <SignedInSales {...props} page="pipeline" />;
export const SignedInSalesDeal = (props: SalesEntry & { dealId: string; reviewPreviewEnabled?: boolean; moves?: boolean }) =>
  <SignedInSales {...props} page="deal" />;
