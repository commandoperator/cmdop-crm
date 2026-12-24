/**
 * Human Sales Review -> scoped query-cache reconciliation.
 *
 * The injected post-submit callback calls this ONLY after the one protected
 * The command fence command has actually reached its backend submit port. A 503/lost reply
 * can already have committed, so it MUST retire old authorized first-page
 * Sales and derived Today facts even while the human Review stays unconfirmed.
 * A 409 means another actor changed the record; a 401/403 means the current
 * principal is no longer entitled to its previous private cached projection.
 * Never clear a different project/actor/auth epoch or unrelated People facts.
 *
 * No native Django POST, authorization, auto-retry, follow-up or provider
 * effects. A future mounted host must pass its CURRENT trusted session epoch,
 * not one read from stale Review labels. No global QueryClient or persistent
 * browser state: this is only a scoped mutation of BaseApp's existing client.
 */
import { purgeSalesScope } from './sales-query-cache.mjs';
import { purgeTodayScope } from './today-query-cache.mjs';

const UUID=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const POSSIBLY_EFFECTIVE=new Set(['verified','unconfirmed','conflict','denied']);

function checked(scope,effect,client){
  if(!client||typeof client.cancelQueries!=='function'||
      typeof client.removeQueries!=='function')
    throw new TypeError('Current one-scoped QueryClient is required');
  if(!scope||!UUID.test(scope.tenantId)||!UUID.test(scope.projectId)||
      !UUID.test(scope.principalId)||!Number.isSafeInteger(scope.sessionVersion)||
      scope.sessionVersion<1)
    throw new TypeError('Current authenticated Sales cache identity required');
  if(!effect||effect.operationId!=='crm_sales_deal_stage'||
      !UUID.test(effect.recordId)||!Number.isSafeInteger(effect.expectedVersion)||
      effect.expectedVersion<1||!POSSIBLY_EFFECTIVE.has(effect.resultState))
    throw new TypeError('Only an actually submitted reviewed nonfinal Deal command may reconcile caches');
}

/** Never refetch here: the next READ must first recheck CURRENT native grants. */
export async function purgeAfterPotentialSalesChange(client,scope,effect){
  checked(scope,effect,client);
  await Promise.all([
    purgeSalesScope(client,scope),
    purgeTodayScope(client,scope),
  ]);
  return {purged:['sales','today'],state:effect.resultState};
}
