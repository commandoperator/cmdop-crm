/**
 * PREVIEW ONLY. Derive exactly one nonterminal stage move from three
 * already reviewed, actor-scoped Django GET responses and the current session.
 *
 * The caller must use guardedSalesRead() for the combined read. This builder
 * does NOT authorize a mutation; the displayed Review is intentionally not
 * passed an onRequestSubmit callback. It has no fetch, JWT, commandId or POST.
 *
 * A later step must re-read these
 * source facts AND current Django grants at submit through the command fence and review attempt
 * fences, then independently verify the server's resulting record version.
 */
import type { Board } from '../_lib/api/generated/models/board.zod';
import type { DealDetail } from '../_lib/api/generated/models/dealDetail.zod';
import type { SalesAccess } from '../_lib/api/generated/models/salesAccess.zod';
import type { SalesReviewFacts, SalesGrant } from '@reforms-crm/ui';
import type { SalesScope } from './sales-read-guard';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const SLUG = /^[A-Za-z0-9_-]{1,64}$/;
const visible = (x: unknown, max: number): x is string => typeof x === 'string' &&
  x.trim().length > 0 && [...x].length <= max && !/[\u0000-\u001f\u007f]/.test(x);
const evidenceText = (x: unknown): x is string => typeof x === 'string' &&
  x.trim().length > 0 && [...x].length <= 10000 &&
  !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(x);

export type SalesReviewSnapshot = Readonly<{
  isAuthenticated: true;
  sessionVersion: string;
  scope: SalesScope;
  target: Readonly<{ entity: 'deal'; id: string; version: number }>;
  facts: SalesReviewFacts;
  stageKeys: Readonly<{ from: string; to: string }>;
  stageOutcomes: Readonly<{ from: 'open'; to: 'open' }>;
}>;

export type SalesPreviewOutcome =
  | Readonly<{ state: 'ready'; selection: SalesReviewSnapshot;
      review: Readonly<{ state: 'ready'; facts: SalesReviewFacts; access: SalesGrant }> }>
  | Readonly<{ state: 'held' | 'denied' | 'conflict' }>;

export function selectedStageChoices(deal: DealDetail, board: Board): Readonly<{
  current: Readonly<{ key: string; name: string; outcome: 'open' }>;
  available: readonly Readonly<{ key: string; name: string; outcome: 'open' }>[];
}> | null {
  if (!deal || !board || !UUID.test(deal.deal?.id ?? '') ||
      deal.outcome !== 'open' ||
      deal.pipeline !== board.pipeline ||
      !SLUG.test(board.pipeline) ||
      !Number.isSafeInteger(deal.deal.version) || deal.deal.version < 1 ||
      !Array.isArray(board.stages) ||
      board.stages.length > 50 ||
      board.stages.some(s => !SLUG.test(s.key) || !visible(s.name, 255) ||
        !['open','won','lost'].includes(s.outcome) || !Array.isArray(s.deals))) return null;
  const currentStages = board.stages.filter(stage => stage.key === deal.deal.stage);
  if (currentStages.length !== 1 || currentStages[0]!.outcome !== 'open') return null;
  const rows = board.stages.flatMap(stage =>
    stage.deals.filter(row => row.id === deal.deal.id).map(row => ({ stage, row })));
  if (rows.length !== 1 ||
      rows[0]!.stage.key !== deal.deal.stage ||
      rows[0]!.row.stage !== deal.deal.stage ||
      rows[0]!.row.version !== deal.deal.version ||
      rows[0]!.row.name !== deal.deal.name) return null;
  // The real board only returns the first server-selected pipeline, and can
  // truncate a stage's rows. A deal absent from the board is NOT an assumed
  // permission or version: this first host declines until fuller data exists.
  const available = board.stages.filter(stage => stage.outcome === 'open' &&
    stage.key !== deal.deal.stage);
  if (!available.length || new Set(board.stages.map(s=>s.key)).size !== board.stages.length) return null;
  return Object.freeze({
    current: Object.freeze({key:currentStages[0]!.key,name:currentStages[0]!.name,outcome:'open' as const}),
    available: Object.freeze(available.map(stage =>
      Object.freeze({key:stage.key,name:stage.name,outcome:'open' as const}))),
  });
}

export function prepareReadOnlyStageReview({
  scope, sessionVersion, isAuthenticated, access, deal, board, to, evidence,
}: Readonly<{
  scope: SalesScope;
  sessionVersion: string | null | undefined;
  isAuthenticated: boolean;
  access: SalesAccess;
  deal: DealDetail;
  board: Board;
  to: string;
  evidence: string;
}>): SalesPreviewOutcome {
  if (!isAuthenticated || !scope ||
      !UUID.test(scope.tenantId) || !UUID.test(scope.projectId) ||
      !UUID.test(scope.principalId) ||
      !visible(sessionVersion, 256) ||
      !access?.read) return {state:'denied'};
  if (!access.change) return {state:'denied'};
  if (!SLUG.test(to) || !evidenceText(evidence)) return {state:'held'};
  const options=selectedStageChoices(deal,board);
  if (!options) return {state:'conflict'};
  const toStage=options.available.find(stage => stage.key === to);
  if (!toStage) return {state:'held'};
  const facts = Object.freeze({
    projectId:scope.projectId,
    projectName:`Project ${scope.projectId}`, // accurate ID, no guessed display name
    actorId:scope.principalId,
    actorName:`Account ${scope.principalId}`,
    recordId:deal.deal.id,
    recordName:deal.deal.name,
    expectedVersion:deal.deal.version,
    operationId:'crm_sales_deal_stage' as const,
    operationName:'Change opportunity stage · preview only',
    before:options.current.name,
    after:toStage.name,
    evidence:evidence.trim(),
    finalStage:false,
  }) satisfies SalesReviewFacts;
  const selection: SalesReviewSnapshot=Object.freeze({
    isAuthenticated:true,
    sessionVersion:sessionVersion!,
    scope:Object.freeze({...scope}),
    target:Object.freeze({entity:'deal',id:deal.deal.id,version:deal.deal.version}),
    facts,
    stageKeys:Object.freeze({from:options.current.key,to:toStage.key}),
    stageOutcomes:Object.freeze({from:'open',to:'open'}),
  });
  return Object.freeze({
    state:'ready' as const,
    selection,
    review:Object.freeze({state:'ready' as const,facts,access:Object.freeze({
      read:true,change:true,final:false,
    })}),
  });
}
