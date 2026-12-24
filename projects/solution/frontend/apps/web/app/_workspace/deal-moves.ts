/** What a person may do with an open deal on the pipeline and the deal page: move, close, take a move back, set its day. */
import { useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import type { DealDetail as DealView, DealDetailState, DealMove, SalesDeskProps } from '@reforms-crm/ui';

import { crmSalesDealFollowUp, crmSalesDealStage, crmSalesDealStageUndo } from '../_lib/api/generated/endpoints/crm/crm';
import type { Board } from '../_lib/api/generated/models/board.zod';
import type { DealDetail } from '../_lib/api/generated/models/dealDetail.zod';
import { crmReviewedSalesAccess } from '../_lib/gateway/browser-reads';
import { purgeSalesScope } from '../_lib/gateway/sales-query-cache.mjs';
import { undoOf } from './deal-undo.ts';
import type { SalesScope } from './sales-session';

const salesWrite = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const statusCode = (error: unknown) => (error instanceof Error && 'statusCode' in error ? error.statusCode : null);
const unknown = 'we do not know if it was saved. Look at the history before you try again.';
const why = (error: unknown) => {
  const code = statusCode(error);
  return code === 409 ? 'the deal changed since you opened it.' : code === 403 ? 'you may not do this.' : code === 400 ? 'this is not possible.' : unknown;
};

const later = (today: string, days: number) => {
  const at = new Date(`${today}T12:00:00`);
  at.setDate(at.getDate() + days);
  return at.toLocaleDateString('sv');
};

type Outcome =
  | Readonly<{ deal: string; kind: 'move' | 'day' | 'undo'; change?: string; state: 'pending' }>
  | Readonly<{ deal: string; kind: 'move' | 'day' | 'undo'; change?: string; state: 'failed'; message: string; stale: boolean }>;

type Given = {
  enabled: boolean; scope: SalesScope; sessionVersion: number | null; deal: DealDetail | null; /** Somebody changed it since it was opened here. */ changed?: boolean; board: Board | null; today: string;
  /** Read the board and the deal again. */
  reload: () => void;
};

export function useDealMoves({ enabled, scope, sessionVersion, deal, changed = false, board, today, reload }: Given) {
  const queryClient = useQueryClient();
  const { tenantId, projectId, principalId } = scope;
  const [grant, setGrant] = useState<{ change: boolean; final: boolean } | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  // One command per deal, version and wish until its outcome is known: a second click repeats it, never adds one.
  const command = useRef<{ key: string; id: string } | null>(null);

  useEffect(() => {
    setGrant(null);
    if (!enabled) return;
    const active = new AbortController();
    crmReviewedSalesAccess(tenantId, projectId, { signal: active.signal })
      .then(access => { if (!active.signal.aborted) setGrant({ change: access.change === true, final: access.final === true }); }).catch(() => undefined);
    return () => active.abort();
  }, [enabled, tenantId, projectId, principalId, sessionVersion]);

  const id = deal?.deal.id;
  const mine = outcome && outcome.deal === id ? outcome : null;
  const stages = board && deal && board.stages.some(stage => stage.key === deal.deal.stage) ? board.stages : null;
  const allowed = enabled && grant?.change === true && stages !== null && deal !== null;
  const open = (key: string) => stages?.find(stage => stage.key === key)?.outcome === 'open';
  // Django asks for the right to final stages on the way in and on the way out.
  const mayMove = (from: string, to: string) => allowed && (grant!.final || (open(from) && open(to)));

  async function send(kind: 'move' | 'day' | 'undo', wish: object, call: (body: { commandId: string; expectedVersion: number }) => Promise<unknown>, change?: string) {
    if (!allowed || !id || mine?.state === 'pending') return;
    const expectedVersion = deal!.deal.version;
    const key = JSON.stringify([kind, id, expectedVersion, wish]);
    if (command.current?.key !== key) command.current = { key, id: crypto.randomUUID() };
    setOutcome({ deal: id, kind, change, state: 'pending' });
    try {
      await call({ commandId: command.current.id, expectedVersion });
      command.current = null;
      setOutcome(null);
    } catch (error) {
      const code = statusCode(error);
      setOutcome({ deal: id, kind, change, state: 'failed', message: why(error), stale: code === 409 });
      // A refusal changed nothing: what the person wrote stays in the form. After a conflict they read the deal again themselves.
      if (code === 400 || code === 403 || (code === 409 && kind === 'move')) return;
    }
    if (sessionVersion !== null) await purgeSalesScope(queryClient, { ...scope, sessionVersion });
    reload();
  }

  const desk: Partial<SalesDeskProps> = !allowed ? {} : {
    moveTargets: stages!.filter(stage => stage.key !== deal!.deal.stage && mayMove(deal!.deal.stage, stage.key)).map(stage => stage.key),
    onMove: (move: DealMove) => void send('move', move, body => crmSalesDealStage(tenantId, projectId, id!, { ...body, ...move }, salesWrite)),
    onReviewDeal: () => { setOutcome(null); reload(); },
    onUndo: (change: string) => {
      const event = deal!.history.find(item => String(item.id) === change);
      if (!event?.fromStage) return;
      const confirmFinal = !open(event.fromStage) || !open(event.toStage);
      void send('undo', { change }, body => crmSalesDealStageUndo(tenantId, projectId, id!, event.id,
        { ...body, evidence: 'Taken back by hand', confirmFinal }, salesWrite), change);
    },
    followUp: { today, choices: [{ label: 'Tomorrow', day: later(today, 1) }, { label: 'In a week', day: later(today, 7) }], onSet: (on: string | null) => void send('day', { on }, body => crmSalesDealFollowUp(tenantId, projectId, id!, { ...body, on }, salesWrite)) },
  };

  /** The deal as the page shows it, with what may be done and what just happened. */
  function detail(view: DealView): DealDetailState {
    if (!allowed || view.id !== id) return { state: 'ready', deal: view };
    const history = view.history.map(event => {
      const index = deal!.history.findIndex(item => String(item.id) === event.id);
      return index < 0 ? event : { ...event, undo: undoOf(deal!.history, index, mayMove) };
    });
    const pending = mine?.state === 'pending';
    return {
      state: 'ready',
      deal: { ...view, followUp: deal!.deal.nextFollowUpOn, facts: view.facts.filter(fact => fact.label !== 'Follow up'), history },
      move: mine?.kind !== 'move' ? (changed ? { state: 'stale', changes: [] } : undefined) : mine.state === 'pending' ? { state: 'pending' }
        : mine.stale ? { state: 'stale', changes: [] } : { state: 'failed', message: mine.message },
      undo: mine?.kind !== 'undo' ? undefined : mine.state === 'pending' ? { id: mine.change!, state: 'pending' }
        : { id: mine.change!, state: 'refused', reason: mine.message },
      followingUp: pending && mine.kind === 'day',
      followFailed: mine?.kind === 'day' && mine.state === 'failed' ? mine.message : undefined,
    };
  }
  return { desk, detail };
}
