/**
 * The command fence, deliberately UNMOUNTED. No browser route, no fetch and no
 * operation authorization. The only transport is an explicitly injected
 * synthetic function. Django remains the sole JWT, Origin, grant, version,
 * final-stage, mutation, receipt and idempotency authority.
 *
 * A command may already have committed if its response is lost. Never retry
 * automatically, never mint a replacement commandId and never claim "failed"
 * after an ambiguous submit. The future browser route requires separate
 * independent review and admission.
 */
import { projectSalesWriteBody } from './sales-write-contract.mjs';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const TARGETS = Object.freeze({
  crm_sales_lead_status: 'lead',
  crm_sales_lead_convert: 'lead',
  crm_sales_deal_stage: 'deal',
  crm_sales_deal_stage_undo: 'deal',
  crm_sales_deal_follow_up: 'deal',
});
const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
const plain = obj => obj !== null && typeof obj === 'object' && !Array.isArray(obj) &&
  [Object.prototype, null].includes(Object.getPrototypeOf(obj));
const options = signal => Object.freeze({
  signal, cache: 'no-store', validation: 'strict', expectedStatus: 200,
});
const marker = state => Object.freeze({ state });

function wellFormed(input) {
  if (!plain(input) || !plain(input.scope) || !plain(input.target)) return null;
  const { scope, target, operationId, body } = input;
  if (typeof operationId !== 'string' || !own(TARGETS, operationId) ||
      target.entity !== TARGETS[operationId] ||
      !UUID.test(scope.tenantId) || !UUID.test(scope.projectId) ||
      typeof scope.principalId !== 'string' || !scope.principalId ||
      !UUID.test(target.id) || !Number.isSafeInteger(target.version) || target.version < 1) return null;
  if (operationId === 'crm_sales_deal_stage_undo') {
    if (!Number.isSafeInteger(target.changeId) || target.changeId < 1) return null;
  } else if (own(target, 'changeId')) return null;
  if (Object.keys(target).some(k => !['entity','id','version','changeId'].includes(k)) ||
      Object.keys(scope).some(k => !['tenantId','projectId','principalId'].includes(k))) return null;
  const payload = projectSalesWriteBody(operationId, body);
  if (!payload || payload.expectedVersion !== target.version) return null;
  // confirmFinal=true is always refused by the source projector. "false"
  // does not authorize transitions to/from final stages; Django refuses them.
  // Snapshot exact validated inputs once. A selected record or session may
  // change while asynchronous preflight awaits a JWT receipt; never let
  // mutable UI objects silently become a different command after review.
  return { scope: Object.freeze({tenantId:scope.tenantId,projectId:scope.projectId,principalId:scope.principalId}),
    target: Object.freeze({entity:target.entity,id:target.id,version:target.version,
      ...(own(target,'changeId')?{changeId:target.changeId}:{})}),
    operationId, payload: Object.freeze(payload) };
}

function checkReceipt(v, scope, prior) {
  return plain(v) && v.tenantId === scope.tenantId &&
    v.projectId === scope.projectId && v.viewerId === scope.principalId &&
    typeof v.accessRevision === 'string' && v.accessRevision.length > 0 &&
    (prior === undefined || v.accessRevision === prior.accessRevision);
}
function checkGrant(v, prior) {
  return plain(v) && v.read === true && v.change === true &&
    typeof v.final === 'boolean' &&
    (prior === undefined || v.final === prior.final);
}
function checkRecord(v, target) {
  return plain(v) && v.id === target.id && v.version === target.version;
}
function httpStatus(response) {
  if (!plain(response) || !Number.isSafeInteger(response.status)) return 0;
  return response.status;
}

/**
 * One gate instance per interactive session, not a network client. "used"
 * survives any 409, aborted request or unknown server outcome for this
 * instance; another human attempt requires explicit refresh/reconciliation.
 * This local latch is defense in depth, NOT durable idempotency.
 */
export function createSourceOnlySalesCommandFence() {
  const used = new Set();
  const inFlight = new Set();
  return async function run(input, signal, deps) {
    const prepared = wellFormed(input);
    if (!prepared || !signal || signal.aborted || !deps ||
        ['receipt','sales','record','submit'].some(k => typeof deps[k] !== 'function')) return marker('held');
    const { scope, target, operationId, payload } = prepared;
    const key = [scope.tenantId,scope.projectId,scope.principalId,payload.commandId].join(':');
    // A second click during the awaited grant/record preflight must not
    // race into a second submit with the same commandId.
    if (used.has(key) || inFlight.has(key)) return marker('held');
    inFlight.add(key);
    try {
    const opts = options(signal);
    let before;
    let access;
    try {
      before = await deps.receipt(scope, opts);
      if (signal.aborted || !checkReceipt(before, scope)) return marker('held');
      access = await deps.sales(scope, opts);
      if (signal.aborted || !checkGrant(access)) return marker('held');
      const record = await deps.record(scope, target, opts);
      if (signal.aborted || !checkRecord(record, target)) return marker('conflict');
      // Re-read the actor and permissions immediately before attempting one
      // command. A race after this point is decided by Django's transaction.
      const current = await deps.receipt(scope, opts);
      if (signal.aborted || !checkReceipt(current, scope, before)) return marker('held');
      const grant = await deps.sales(scope, opts);
      if (signal.aborted || !checkGrant(grant, access)) return marker('held');
    } catch {
      return marker('held'); // Never interpret an unavailable grant as an empty/allowed one.
    }

    used.add(key); // Latch BEFORE the only submit attempt, even on unknown network outcome.
    let response;
    try {
      response = await deps.submit(Object.freeze({
        scope: Object.freeze({ ...scope }),
        target: Object.freeze({ ...target }),
        operationId, body: payload,
      }), opts);
    } catch {
      return marker('unconfirmed'); // May already be committed, never automatically retry.
    }
    if (signal.aborted) return marker('unconfirmed');
    const code = httpStatus(response);
    if (code === 401 || code === 403) return marker('denied');
    if (code === 409) return marker('conflict'); // Django's 409 requires a fresh read; no replay here.
    if (code !== 200 || !plain(response.body) ||
        response.body.id !== target.id || response.body.version !== target.version + 1)
      return marker('unconfirmed');

    // A successful HTTP reply is not enough to publish a mutated record.
    // It may be a server-side effect even if a later grant/scope read fails.
    try {
      const current = await deps.receipt(scope, opts);
      if (signal.aborted || !checkReceipt(current, scope, before)) return marker('unconfirmed');
      const grant = await deps.sales(scope, opts);
      if (signal.aborted || !checkGrant(grant, access)) return marker('unconfirmed');
      const record = await deps.record(scope, target, opts);
      if (signal.aborted || !plain(record) || record.id !== target.id ||
          record.version !== response.body.version) return marker('unconfirmed');
    } catch {
      return marker('unconfirmed');
    }
    return marker('verified');
    } finally {
      inFlight.delete(key);
    }
  };
}
