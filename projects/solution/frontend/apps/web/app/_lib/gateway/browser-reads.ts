/**
 * Only independently reviewed CRM browser reads use the /api transport.
 * Their generated URL/schema/type remain authoritative; do not edit Orval.
 * All other generated CRM operations keep their existing, narrow Next routes.
 */
import { djangoFetch, type DjangoRequestInit } from '@djangocfg/api';
import {
  getCrmDirectoryAccessUrl, getCrmWorkspaceInboxAccessUrl, getCrmWorkspaceObligationsUrl,
  getCrmSalesAccessUrl, getCrmSalesLeadUrl, getCrmSalesDealUrl,
  getCrmSalesLeadsUrl, getCrmSalesBoardUrl, getCrmSalesLeadStatusUrl,
} from '../api/generated/endpoints/crm/crm';
import { DirectoryAccess } from '../api/generated/models/directoryAccess.zod';
import { WorkspaceInboxReceipt } from '../api/generated/models/workspaceInboxReceipt.zod';
import { Obligations } from '../api/generated/models/obligations.zod';
import { SalesAccess } from '../api/generated/models/salesAccess.zod';
import { LeadDetail } from '../api/generated/models/leadDetail.zod';
import { DealDetail } from '../api/generated/models/dealDetail.zod';
import { LeadState } from '../api/generated/models/leadState.zod';
import { LeadPage } from '../api/generated/models/leadPage.zod';
import { Board } from '../api/generated/models/board.zod';

type ReadSchema = typeof DirectoryAccess | typeof WorkspaceInboxReceipt | typeof Obligations
  | typeof SalesAccess | typeof LeadDetail | typeof DealDetail | typeof LeadPage | typeof Board;

function readOptions(schema: ReadSchema,
  options?: DjangoRequestInit): DjangoRequestInit {
  // Do not let an origin=direct request option bypass the same-origin Web gate.
  const { origin: _direct, ...remaining } = options ?? {};
  return {
    ...remaining, method: 'GET', origin: undefined, schema,
    validation: 'strict', expectedStatus: 200, cache: 'no-store',
  };
}

export function crmDirectoryAccess(tenantId: string, projectId: string, options?: DjangoRequestInit) {
  return djangoFetch<DirectoryAccess>(
    `/api${getCrmDirectoryAccessUrl(tenantId, projectId)}`,
    readOptions(DirectoryAccess, options),
  );
}

export function crmWorkspaceInboxAccess(tenantId: string, projectId: string, options?: DjangoRequestInit) {
  return djangoFetch<WorkspaceInboxReceipt>(
    `/api${getCrmWorkspaceInboxAccessUrl(tenantId, projectId)}`,
    readOptions(WorkspaceInboxReceipt, options),
  );
}

/** The only new Today read; no browser ability to call unrelated CRM operations. */
export function crmWorkspaceObligations(tenantId: string, projectId: string, options?: DjangoRequestInit) {
  return djangoFetch<Obligations>(
    `/api${getCrmWorkspaceObligationsUrl(tenantId, projectId)}`,
    readOptions(Obligations, options),
  );
}

/** Read only. Every Sales POST/PUT remains absent from this adapter. */
export function crmReviewedSalesAccess(tenantId: string, projectId: string, options?: DjangoRequestInit) {
  return djangoFetch<SalesAccess>(
    `/api${getCrmSalesAccessUrl(tenantId, projectId)}`,
    readOptions(SalesAccess, options),
  );
}

export function crmReviewedSalesLead(tenantId: string, projectId: string, leadId: string, options?: DjangoRequestInit) {
  return djangoFetch<LeadDetail>(
    `/api${getCrmSalesLeadUrl(tenantId, projectId, leadId)}`,
    readOptions(LeadDetail, options),
  );
}

export function crmReviewedSalesDeal(tenantId: string, projectId: string, dealId: string, options?: DjangoRequestInit) {
  return djangoFetch<DealDetail>(
    `/api${getCrmSalesDealUrl(tenantId, projectId, dealId)}`,
    readOptions(DealDetail, options),
  );
}

/** Only six status values, canonical UUID cursor, and a 1–50 page request. */
export type ReviewedSalesLeadsParams = {
  status?: 'new' | 'contacted' | 'qualified' | 'not_now' | 'spam' | 'converted';
  limit?: number;
  after?: string;
};

export function crmReviewedSalesLeads(tenantId: string, projectId: string,
  params?: ReviewedSalesLeadsParams, options?: DjangoRequestInit) {
  const query = params ? { status: params.status, limit: params.limit, after: params.after } : undefined;
  return djangoFetch<LeadPage>(
    `/api${getCrmSalesLeadsUrl(tenantId, projectId, query)}`,
    readOptions(LeadPage, options),
  );
}

/**
 * The one Sales write a production deployment may switch on (`Deploy.lead_marks`): a person's mark on one lead.
 * The caller keeps `commandId` until it knows the outcome, so a repeat never marks twice. No automatic retry.
 */
export function crmMarkLead(tenantId: string, projectId: string, leadId: string,
  body: { commandId: string; expectedVersion: number; status: 'new' | 'contacted' | 'not_now' | 'spam' }) {
  return djangoFetch<LeadState>(`/api${getCrmSalesLeadStatusUrl(tenantId, projectId, leadId)}`, {
    method: 'POST', origin: undefined, cache: 'no-store', expectedStatus: 200, validation: 'strict', schema: LeadState,
    // The write boundary answers 406 to a request that does not ask for JSON.
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
}

const PIPELINE_KEY = /^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$/;

/**
 * The first server-selected pipeline, or one pipeline the board itself listed (callers pass only a key from a
 * board they already read). Never a free-form query: a key outside the reviewed shape is refused before any request.
 */
export function crmReviewedSalesBoard(tenantId: string, projectId: string, options?: DjangoRequestInit, pipeline?: string) {
  if (pipeline !== undefined && !PIPELINE_KEY.test(pipeline)) throw new TypeError('Unreviewed pipeline key');
  return djangoFetch<Board>(
    `/api${getCrmSalesBoardUrl(tenantId, projectId, pipeline === undefined ? undefined : { pipeline })}`,
    readOptions(Board, options),
  );
}

/**
 * A shipped page's read under its own consumer's routes. The URL is built by the host
 * (`_workspace/consumer-read.ts`), never by the page; the gateway passes only the reads the
 * deployment declared under their pinned digest, and the page's own client parses the body strictly.
 */
export function crmConsumerRead(url: string, options: { signal: AbortSignal }) {
  if (!/^\/api\/apix\/crm\/tenants\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/ext\/[a-z][a-z0-9-]{1,31}\/(?:[a-z0-9][a-z0-9-]{0,63}\/){1,4}$/.test(url))
    throw new TypeError('Unreviewed consumer read');
  return djangoFetch<unknown>(url, {
    method: 'GET', origin: undefined, signal: options.signal, expectedStatus: 200, cache: 'no-store',
  });
}
