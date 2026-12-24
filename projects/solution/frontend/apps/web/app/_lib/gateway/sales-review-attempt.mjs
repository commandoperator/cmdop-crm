/**
 * Human Review -> the previously qualified command fence
 * command fence for the nonfinal stage move.
 *
 * This module is deliberately NOT imported by any mounted Web route/page.
 * It accepts injected, project-scoped dependencies; it does not fetch, mint a
 * bearer, look up a browser session, grant access, or send a provider command.
 * The command fence and Django remain actual JWT, current workspace/sales grant, version,
 * transactional idempotency and authoritative effect/readback gates.
 *
 * Human Review is a displayed intent, not server authority. All final-stage
 * moves, operations other than a nonterminal stage move, auto-retries,
 * implicit session inheritance and unknown outcomes remain held.
 */
import { createSourceOnlySalesCommandFence } from './sales-command-fence.mjs';
import { purgeAfterPotentialSalesChange } from './sales-cache-reconciliation.mjs';
import { projectSalesWriteBody } from './sales-write-contract.mjs';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const own = (o,k) => Object.prototype.hasOwnProperty.call(o,k);
const plain = x => x!==null && typeof x==='object' && !Array.isArray(x) &&
  [Object.prototype,null].includes(Object.getPrototypeOf(x));
const positiveVersion = x => Number.isSafeInteger(x) && x>0;
const safeText = x => typeof x==='string' && x.trim() && x.length<=512 &&
  !/[\u0000-\u001f\u007f]/.test(x);
const bodyText = x => typeof x==='string' && x.trim() && x.length<=10000 &&
  !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(x);
const halt = state => Object.freeze({state});

/**
 * Frozen slice of exact facts visible to the operator. Selection is NOT a
 * durable proof: this is checked again against current auth/selection before
 * command fence, and at submit boundary after the command fence's two pre-reads.
 */
function snapshot(value) {
  if (!plain(value) || !plain(value.scope) || !plain(value.target) ||
      !plain(value.facts)) return null;
  const {scope,target,facts}=value;
  if (value.isAuthenticated!==true || !safeText(value.sessionVersion) ||
      !UUID.test(scope.tenantId) || !UUID.test(scope.projectId) ||
      !safeText(scope.principalId) || target.entity!=='deal' ||
      !UUID.test(target.id) || !positiveVersion(target.version) ||
      own(target,'changeId') || !UUID.test(facts.actorId) ||
      facts.actorId!==scope.principalId || facts.projectId!==scope.projectId ||
      facts.recordId!==target.id || facts.expectedVersion!==target.version ||
      facts.operationId!=='crm_sales_deal_stage' ||
      facts.finalStage!==false ||
      !safeText(facts.projectName) || !safeText(facts.actorName) ||
      !safeText(facts.recordName) || !safeText(facts.operationName) ||
      !safeText(facts.before) || !safeText(facts.after) ||
      !bodyText(facts.evidence) || !plain(value.stageKeys) || !plain(value.stageOutcomes) ||
      !safeText(value.stageKeys.from) || !safeText(value.stageKeys.to) ||
      value.stageKeys.from===value.stageKeys.to ||
      // Deny moving INTO or OUT of any terminal stage. The source of this
      // enum must be the currently selected, authorized pipeline metadata;
      // finalStage:false alone is not adequate evidence.
      value.stageOutcomes.from!=='open' || value.stageOutcomes.to!=='open') return null;
  if (Object.keys(scope).some(x=>!['tenantId','projectId','principalId'].includes(x)) ||
      Object.keys(target).some(x=>!['entity','id','version'].includes(x)) ||
      Object.keys(value.stageKeys).some(x=>!['from','to'].includes(x)) ||
      Object.keys(value.stageOutcomes).some(x=>!['from','to'].includes(x))) return null;

  return Object.freeze({
    isAuthenticated:true,sessionVersion:value.sessionVersion,
    scope:Object.freeze({tenantId:scope.tenantId,projectId:scope.projectId,principalId:scope.principalId}),
    target:Object.freeze({entity:'deal',id:target.id,version:target.version}),
    facts:Object.freeze({
      projectId:facts.projectId,projectName:facts.projectName,
      actorId:facts.actorId,actorName:facts.actorName,
      recordId:facts.recordId,recordName:facts.recordName,
      expectedVersion:facts.expectedVersion,operationId:facts.operationId,
      operationName:facts.operationName,before:facts.before,after:facts.after,
      evidence:facts.evidence,finalStage:false,
    }),
    stageKeys:Object.freeze({from:value.stageKeys.from,to:value.stageKeys.to}),
    stageOutcomes:Object.freeze({from:'open',to:'open'}),
  });
}

function validInput(input) {
  if (!plain(input) || !plain(input.selection) || !plain(input.body)) return null;
  const selected=snapshot(input.selection);
  if (!selected || !UUID.test(input.body.commandId)) return null;
  const body=projectSalesWriteBody('crm_sales_deal_stage',input.body);
  if (!body || body.stage!==selected.stageKeys.to ||
      body.evidence!==selected.facts.evidence ||
      body.expectedVersion!==selected.target.version ||
      // Here the ONLY qualified move is nonterminal, regardless of
      // what a client-provided Sales grant or descriptive label may say.
      body.confirmFinal===true) return null;
  // The visible labels are project-owned; never attempt to derive an
  // authorization or a stage key from their human-facing wording.
  return Object.freeze({ selection:selected, body:Object.freeze(body) });
}

const asComparable=x=>JSON.stringify(x);

function selectedNow(current,original) {
  const candidate=snapshot(current);
  return candidate!==null && asComparable(candidate)===asComparable(original);
}

/**
 * One returned adapter belongs to ONE opened human Review session, not a
 * transport or application singleton. At most one command attempt may start
 * for a tenant/project/actor/record PRE-WRITE version in that session, even
 * if the UI regenerates a commandId, changes the proposal or renews its auth
 * session after an unknown response. A genuinely newer server revision may
 * start a separately reviewed command with a fresh commandId.
 * The persistent Django commandId/expectedVersion contract remains authoritative.
 *
 * deps.current() is the host's live authenticated selection, not user input
 * and not a permanent capability. deps.receipt/sales/record/submit are the
 * exact injected command fence ports. This code never constructs them from a URL.
 * A cache-aware host supplies synchronous deps.currentCache(), returning its
 * BaseApp queryClient and current authenticated identity (with the numeric SDK
 * sessionVersion). Cacheless synthetic callers may omit the port.
 */
export function createSourceOnlySalesReviewAttempt() {
  const attempted=new Set();
  const fence=createSourceOnlySalesCommandFence();
  return async function attempt(input,signal,deps) {
    const prepared=validInput(input);
    if (!prepared || !signal || signal.aborted || !deps ||
        typeof deps.current!=='function' ||
        ['receipt','sales','record','submit'].some(x=>typeof deps[x]!=='function'))
      return halt('held');
    const {selection,body}=prepared;
    // An unknown/lost write response must not allow a different commandId,
    // changed visible facts or a fresh browser session to send again against
    // the SAME prewrite record. This matches the existing human Review UI
    // latch. Only a separately fetched NEW server revision unlocks a new
    // source-only review. Django still enforces durable idempotency/grants.
    const key=[
      selection.scope.tenantId,selection.scope.projectId,
      selection.scope.principalId,selection.target.id,selection.target.version,
    ].join(':');
    if (attempted.has(key)) return halt('held');
    attempted.add(key); // never re-enter, even if a preflight or HTTP reply is lost
    try {
      if (!selectedNow(await deps.current(),selection) || signal.aborted) return halt('held');
    } catch { return halt('held'); }

    // The command fence rechecks workspace actor/project, grants and revision twice. Its
    // generic record read only tests id/version, which is not enough to prove
    // that this PARTICULAR Deal stage transition happened. The injected
    // current native DealDetail read must be projected to the flat, exact
    // id/version/stage/outcome contract, once before and once after the write.
    // Neither a matching HTTP 200 nor an unrelated version increment proves
    // that the selected destination stage is now current.
    let recordReads=0;
    let submittedCache;
    let cacheContextRejected=false;
    const ports={
      receipt:deps.receipt,sales:deps.sales,
      record:async(scope,target,options)=>{
        const record=await deps.record(scope,target,options);
        if (!plain(record) || record.id!==target.id ||
            !positiveVersion(record.version) ||
            typeof record.stage!=='string' || record.outcome!=='open')
          throw new Error('current Deal stage read is incomplete or denied');
        const expectedStage=recordReads===0?selection.stageKeys.from:selection.stageKeys.to;
        const expectedVersion=target.version+(recordReads===0?0:1);
        recordReads++;
        if (record.version===expectedVersion && record.stage!==expectedStage)
          throw new Error('current Deal stage differs from the reviewed transition');
        // Preserve the command fence's own 409/conflict and post-write unknown handling
        // when the version differs; never claim success for a different stage.
        return Object.freeze({id:record.id,version:record.version});
      },
      submit:async(command,options)=>{
        // This last selection check refuses project/session switches after
        // the async grant preflight and BEFORE the sole HTTP command.
        if (!selectedNow(await deps.current(),selection) || signal.aborted)
          throw new Error('current human Review selection changed before submit');
        if (deps.currentCache!==undefined) {
          try {
            const {queryClient,identity}=deps.currentCache();
            const cacheScope={...identity};
            if (!positiveVersion(cacheScope.sessionVersion) ||
                Object.keys(selection.scope).some(key=>cacheScope[key]!==selection.scope[key]) ||
                typeof queryClient?.cancelQueries!=='function' ||
                typeof queryClient?.removeQueries!=='function' || signal.aborted)
              throw new TypeError('Current authenticated Sales cache context is invalid');
            // Capture the submitting epoch before transport. Auth may rotate
            // while the command or the native readback is in flight.
            submittedCache={queryClient,scope:cacheScope};
          } catch (error) {
            cacheContextRejected=true;
            throw error;
          }
        }
        const response=await deps.submit(command,options);
        if (plain(response) && response.status===200 &&
            (!plain(response.body) ||
             response.body.stage!==selection.stageKeys.to ||
             response.body.outcome!=='open'))
          return Object.freeze({status:503}); // 200 is ambiguous, never retry
        return response;
      },
    };
    const target=selection.target,scope=selection.scope;
    let result;
    try {
      result=await fence({
        scope:{...scope},target:{...target},
        operationId:'crm_sales_deal_stage',body:{...body},
      },signal,ports);
    } catch {
      // Any post-submit transport exception may mean a committed effect.
      result=halt('unconfirmed');
    }
    if (cacheContextRejected) return halt('held');
    const resultState=['verified','held','conflict','denied'].includes(result?.state)
      ? result.state : 'unconfirmed';
    if (submittedCache) {
      try {
        await purgeAfterPotentialSalesChange(submittedCache.queryClient,submittedCache.scope,{
          operationId:'crm_sales_deal_stage',
          recordId:target.id,expectedVersion:target.version,resultState,
        });
      } catch {
        // Do not present verified success while the scoped cache can be stale.
        if (resultState==='verified') return halt('unconfirmed');
      }
    }
    if (resultState!=='verified') return halt(resultState);
    // The command fence has already checked the actual native record/permission readback,
    // but the UI could have switched session while it was doing that.
    try {
      if (!selectedNow(await deps.current(),selection) || signal.aborted)
        return halt('unconfirmed');
    } catch { return halt('unconfirmed'); }
    return Object.freeze({state:'verified',newVersion:target.version+1});
  };
}
