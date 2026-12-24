/**
 * Pure current actor/project/grant read fence. No browser service or JWT
 * implementation is imported so the exact guard is independently testable.
 */
export type SalesScope = Readonly<{
  tenantId: string; projectId: string; principalId: string;
}>;
type Receipt = Readonly<{
  tenantId: string; projectId: string; viewerId: string; accessRevision: string;
}>;
type Grant = Readonly<{ read: boolean; change: boolean; final: boolean }>;
export type SalesReadOptions = Readonly<{
  signal: AbortSignal; cache: 'no-store'; expectedStatus: 200; validation: 'strict';
}>;
/** Current native workspace grant digest from the SAME already-verified
 * pre-read receipt. No third request and no permission decision in the cache. */
export type SalesReadContext = Readonly<{ accessRevision: string }>;
export type SalesReadDependencies = Readonly<{
  receipt: (tenantId: string, projectId: string, options: SalesReadOptions) => Promise<Receipt>;
  sales: (tenantId: string, projectId: string, options: SalesReadOptions) => Promise<Grant>;
}>;

export function salesReadOptions(signal: AbortSignal): SalesReadOptions {
  return { signal, cache: 'no-store', expectedStatus: 200, validation: 'strict' };
}

/**
 * Pre/read/post receipt gate: no publish when a grant or actor changes mid-read.
 * Receipt is deliberately also required: Sales-only callers without desk actor
 * attestation cannot use these desk pages. Sales read remains Django-owned.
 */
export async function guardedSalesReadCore<T>(
  scope: SalesScope, signal: AbortSignal,
  read: (options: SalesReadOptions, context: SalesReadContext) => Promise<T>,
  deps: SalesReadDependencies,
): Promise<T> {
  const options = salesReadOptions(signal);
  const checkAlive = () => {
    if (signal.aborted) throw new Error('Sales read aborted');
  };
  const checkReceipt = (value: Receipt) => {
    if (value.tenantId !== scope.tenantId || value.projectId !== scope.projectId ||
        value.viewerId !== scope.principalId || !value.accessRevision) {
      throw new Error('Sales viewer or workspace changed');
    }
  };
  checkAlive();
  const before = await deps.receipt(scope.tenantId, scope.projectId, options);
  checkAlive(); checkReceipt(before);
  const grant = await deps.sales(scope.tenantId, scope.projectId, options);
  checkAlive();
  if (grant.read !== true) throw new Error('Sales read not permitted');
  const data = await read(options, { accessRevision: before.accessRevision });
  checkAlive();
  const afterGrant = await deps.sales(scope.tenantId, scope.projectId, options);
  checkAlive();
  if (afterGrant.read !== true || afterGrant.change !== grant.change || afterGrant.final !== grant.final)
    throw new Error('Sales grant changed during read');
  const after = await deps.receipt(scope.tenantId, scope.projectId, options);
  checkAlive(); checkReceipt(after);
  if (before.accessRevision !== after.accessRevision)
    throw new Error('Workspace grant changed during read');
  return data;
}

// Even an actual sales_change/sales_final grant cannot authorize a write here.
export const readOnlySalesGrant = Object.freeze({ read: true, change: false, final: false });
