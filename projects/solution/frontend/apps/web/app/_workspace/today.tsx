'use client';

import { ProjectAccess, ProjectPane } from './project-access';
import { useSession } from '@djangocfg/api/auth';
import { useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@djangocfg/ui-core';
import { crmPaths } from '../_lib/routes.ts';
import { ObligationDesk, SalesDealTab, type DeskFilter, type DeskQueueState } from '@reforms-crm/ui';
import { useEffect, useRef, useState } from 'react';

import { Obligations } from '../_lib/api/generated/models/obligations.zod';
import type { DealDetail } from '../_lib/api/generated/models/dealDetail.zod';
import { crmWorkspaceInboxAccess, crmWorkspaceObligations, crmReviewedSalesDeal } from '../_lib/gateway/browser-reads';
import {
  todayHostView, todayLead, todayPerson, unknownTodayCounts,
  type TodayProfile,
} from './today-view';
import { guardedSalesRead } from './sales-session';
import { salesReadText } from './sales-text';
import { currentTodayDeal, todayDealCandidate, todayDealHref } from './today-deal';
import { readTodayCached, purgeTodayScope } from '../_lib/gateway/today-query-cache.mjs';

type DealSnapshot = { obligationId: string; dealId: string; detail: DealDetail };

type Snapshot =
  | { state: 'loading' | 'denied' | 'unavailable' }
  | { state: 'ready'; read: Obligations };

const read = (signal: AbortSignal) => ({ signal, cache: 'no-store', expectedStatus: 200, validation: 'strict' }) as const;
function denied(error: unknown): boolean {
  return error instanceof Error && error.name === 'APIError' && 'statusCode' in error && error.statusCode === 403;
}

/** The one selected, project-scoped read. Never retains a prior identity's rows. */
function TodayDesk({ tenantId, projectId, principalId, sessionVersion, profile, salesEnabled }: {
  tenantId: string; projectId: string; principalId: string; sessionVersion: number | null;
  profile: TodayProfile; salesEnabled: boolean;
}) {
  const { navigate } = useNavigate();
  const queryClient = useQueryClient();
  const [state, setState] = useState<Snapshot>({ state: 'loading' });
  const [filter, setFilter] = useState<DeskFilter>('today');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [currentDeal, setCurrentDeal] = useState<DealSnapshot | null>(null);
  const navigation = useRef<AbortController | null>(null);
  const currentSelection = useRef<string | null>(selectedId);
  currentSelection.current = selectedId;

  useEffect(() => {
    let alive = true;
    let current: AbortController | null = null;
    // Focus and explicit Retry demand fresh obligations; warm route remounts
    // reuse the bounded first read only after native permission revalidation.
    const refresh = (force = false, quiet = false) => {
      current?.abort();
      const active = new AbortController();
      current = active;
      if (!quiet) { setSelectedId(null); setState({ state: 'loading' }); }
      void (async () => {
        // Pre- and post-read workspace receipts ensure a changed project grant
        // cannot publish an earlier obligations result into a new session.
        const before = await crmWorkspaceInboxAccess(tenantId, projectId, read(active.signal));
        if (before.tenantId !== tenantId || before.projectId !== projectId || before.viewerId !== principalId)
          throw new Error('Workspace identity changed');
        const scope = { tenantId, projectId, principalId, sessionVersion };
        const cached = typeof sessionVersion === 'number' &&
          Number.isSafeInteger(sessionVersion) && sessionVersion > 0;
        // Missing/refreshing SDK epoch preserves ORIGINAL guarded no-cache read.
        const facts = cached
          ? await readTodayCached(queryClient, scope, before.accessRevision,
              (sharedSignal: AbortSignal) => crmWorkspaceObligations(tenantId, projectId, read(sharedSignal)),
              (payload: Obligations) => Obligations.parse(payload), { refresh: force })
          : await crmWorkspaceObligations(tenantId, projectId, read(active.signal));
        const after = await crmWorkspaceInboxAccess(tenantId, projectId, read(active.signal));
        if (before.accessRevision !== after.accessRevision || after.viewerId !== principalId ||
            after.tenantId !== tenantId || after.projectId !== projectId)
          throw new Error('Workspace access changed during read');
        if (alive && !active.signal.aborted) setState({ state: 'ready', read: facts });
      })().catch(async error => {
        if (!alive || active.signal.aborted || (quiet && !denied(error))) return;
        // A failed/mismatched latest native receipt never leaves a previous
        // permitted Today projection in the matching QueryClient namespace.
        if (typeof sessionVersion === 'number' && sessionVersion > 0)
          await purgeTodayScope(queryClient, { tenantId, projectId, principalId, sessionVersion });
        if (alive && !active.signal.aborted)
          setState({ state: denied(error) ? 'denied' : 'unavailable' });
      });
    };
    const onFocus = () => refresh(true, true);
    const onRestore = (event: PageTransitionEvent) => { if (event.persisted) refresh(true); };
    window.addEventListener('focus', onFocus);
    window.addEventListener('pageshow', onRestore);
    refresh(revision > 0);
    return () => {
      alive = false;
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('pageshow', onRestore);
      current?.abort();
    };
  }, [tenantId, projectId, principalId, sessionVersion, revision, queryClient]);

  // The Sales flag is separate from Today and passed only by the server.
  // Even when both flags are true, the selected obligation does NOT authorize
  // a Deal. Django's Sales grant and current actor receipt are re-read below.
  const view = state.state === 'ready' ? todayHostView(state.read, profile, filter) : null;
  const candidate = state.state === 'ready' && salesEnabled && selectedId &&
    view?.rows.some(row => row.id === selectedId)
    ? todayDealCandidate(state.read, selectedId) : null;
  const queue: DeskQueueState = view ? { state:'ready', rows:view.rows }
    : { state:state.state === 'ready' ? 'unavailable' : state.state };

  useEffect(() => {
    navigation.current?.abort();
    setCurrentDeal(null);
    if (!candidate || !salesEnabled) return;
    const active = new AbortController();
    void guardedSalesRead({ tenantId, projectId, principalId }, active.signal, options =>
      crmReviewedSalesDeal(tenantId, projectId, candidate.dealId, options),
    ).then(detail => {
      if (!active.signal.aborted && currentTodayDeal(candidate, detail)) {
        setCurrentDeal({ obligationId: candidate.obligationId, dealId: candidate.dealId, detail });
      }
    }).catch(() => {
      // Sales denied/unavailable is NOT an empty known-zero deal, and must not
      // invalidate separately authorized mail/Today facts.
      if (!active.signal.aborted) setCurrentDeal(null);
    });
    return () => { active.abort(); navigation.current?.abort(); };
  }, [tenantId, projectId, principalId, salesEnabled, candidate?.obligationId,
      candidate?.dealId, candidate?.contactId, candidate?.dueOn, candidate?.revision]);

  function openCurrentDeal(dealId: string) {
    if (!salesEnabled || !candidate || !currentDeal ||
        currentDeal.obligationId !== candidate.obligationId ||
        currentDeal.dealId !== candidate.dealId || dealId !== candidate.dealId ||
        currentSelection.current !== candidate.obligationId) return;
    const target = todayDealHref(projectId, dealId);
    if (!target) return;
    navigation.current?.abort();
    const active = new AbortController();
    navigation.current = active;
    // A view from 10 seconds ago does not authorize navigation now. Re-read
    // obligation membership, the exact Deal and current Sales+Desk grants.
    void guardedSalesRead({ tenantId, projectId, principalId }, active.signal, async options => {
      const fresh = await crmWorkspaceObligations(tenantId, projectId, options);
      const candidateNow = todayDealCandidate(fresh, candidate.obligationId);
      if (!candidateNow || candidateNow.dealId !== candidate.dealId ||
          candidateNow.contactId !== candidate.contactId || candidateNow.dueOn !== candidate.dueOn ||
          candidateNow.revision !== candidate.revision) throw new Error('Today follow-up changed');
      const detail = await crmReviewedSalesDeal(tenantId, projectId, dealId, options);
      if (!currentTodayDeal(candidateNow, detail)) throw new Error('Deal changed during navigation');
      return detail;
    }).then(() => {
      if (!active.signal.aborted && currentSelection.current === candidate.obligationId)
        navigate(target, { scroll: true });
    }).catch(() => {
      if (!active.signal.aborted) {
        setCurrentDeal(null);
        // Re-read Today rather than leaving the stale link on the screen.
        setRevision(value => value + 1);
      }
    });
  }

  const basePerson = view ? todayPerson(view.all, selectedId) : null;
  const person = basePerson && candidate && salesEnabled &&
    currentDeal?.obligationId === candidate.obligationId &&
    currentDeal.dealId === candidate.dealId && currentTodayDeal(candidate, currentDeal.detail)
    ? { ...basePerson, tabs: { ...basePerson.tabs, deal: {
        state: 'ready' as const,
        content: <SalesDealTab deal={currentDeal.detail.deal}
          pipelineName={currentDeal.detail.pipeline} stageName={currentDeal.detail.deal.stage}
          text={salesReadText} onOpenDeal={openCurrentDeal} />,
      } } }
    : basePerson;
  return (
    <ProjectPane label="Today">
      <nav aria-label="Project pages" className="py-2">
        <Link prefetch={false} href={crmPaths.inbox(projectId)}>Back to inbox</Link>{' · '}
        <Link prefetch={false} href={crmPaths.people(projectId)}>People</Link>
      </nav>
      <ObligationDesk
        title="Today" lead={todayLead(profile)}
        counts={view?.counts ?? unknownTodayCounts}
        filter={filter} notice={view?.notice}
        queue={queue} selectedId={selectedId} person={person}
        work={null}
        onFilter={next => { setSelectedId(null); setFilter(next); }}
        onSelect={setSelectedId}
        onRetry={() => setRevision(n => n + 1)}
        chooseProjectHref={crmPaths.projects()}
      />
    </ProjectPane>
  );
}

export function SignedInToday({ tenantId, projectId, profile, salesEnabled }: {
  tenantId: string | null; projectId: string; profile: TodayProfile; salesEnabled: boolean;
}) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  if (!isAuthenticated || !principalId || !tenantId) return <ProjectAccess message="No workspace available." />;
  // Changed actor/session/project remounts and destroys any earlier state.
  const key = JSON.stringify([tenantId, projectId, principalId, sessionVersion, profile, salesEnabled]);
  const cacheEpoch = typeof sessionVersion === 'number' &&
    Number.isSafeInteger(sessionVersion) && sessionVersion > 0 ? sessionVersion : null;
  return <TodayDesk key={key} tenantId={tenantId} projectId={projectId}
    principalId={principalId} sessionVersion={cacheEpoch} profile={profile}
    salesEnabled={salesEnabled} />;
}
