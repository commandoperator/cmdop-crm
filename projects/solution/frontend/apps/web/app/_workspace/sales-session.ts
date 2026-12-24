/**
 * Sales host transport: Django remains current JWT/grant authority.
 * No command, provider or generic CRM browser permission is used here.
 */
import { crmReviewedSalesAccess } from '../_lib/gateway/browser-reads';
import {
  guardedSalesReadCore, type SalesScope, type SalesReadOptions, type SalesReadContext,
  type SalesReadDependencies,
} from './sales-read-guard';

export { salesReadOptions, readOnlySalesGrant, type SalesScope } from './sales-read-guard';

const defaultDeps: SalesReadDependencies = {
  // Who reads and under which grants comes from Sales itself: a project without a mailbox has leads too.
  receipt: crmReviewedSalesAccess,
  sales: crmReviewedSalesAccess,
};

export async function guardedSalesRead<T>(scope: SalesScope, signal: AbortSignal,
  read: (options: SalesReadOptions, context: SalesReadContext) => Promise<T>): Promise<T> {
  return guardedSalesReadCore(scope, signal, read, defaultDeps);
}

export function salesDenied(error: unknown): boolean {
  return error instanceof Error && error.name === 'APIError' && 'statusCode' in error &&
    (error.statusCode === 401 || error.statusCode === 403);
}
