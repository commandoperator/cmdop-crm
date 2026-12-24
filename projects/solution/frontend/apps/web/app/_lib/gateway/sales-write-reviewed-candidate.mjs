/**
 * Five exact Sales write contracts and the pinned
 * product integration candidate. The usual served Web proxy stays eight GET,
 * with POST/PUT default 404. Under three explicit nonproduction stage gates,
 * the SAME single Next route uses this separate 13-operation literal digest
 * and only the previously audited bounded write projector. Source
 * review does not grant JWT, sales_change, command consent or rollout.
 * The original eight-GET reviewedOperations/approvedSha256 are not changed.
 */
import { reviewedOperations } from './reviewed-operations.ts';

const uuid = Object.freeze({ type: 'string', format: 'uuid' });
const changeId = Object.freeze({ type: 'integer', minimum: 1, maximum: 2147483647 });
const root = Object.freeze({ tenant_id: uuid, project_id: uuid });
const lead = Object.freeze({ ...root, lead_id: uuid });
const deal = Object.freeze({ ...root, deal_id: uuid });

export const sourceOnlySalesWriteOperations = Object.freeze([
  {
    operationId: 'crm_sales_lead_status', method: /** @type {const} */ ('POST'),
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/{lead_id}/status/',
    pathParameters: lead, query: {},
  },
  {
    operationId: 'crm_sales_lead_convert', method: /** @type {const} */ ('POST'),
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/{lead_id}/convert/',
    pathParameters: lead, query: {},
  },
  {
    operationId: 'crm_sales_deal_stage', method: /** @type {const} */ ('POST'),
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/deals/{deal_id}/stage/',
    pathParameters: deal, query: {},
  },
  {
    operationId: 'crm_sales_deal_stage_undo', method: /** @type {const} */ ('POST'),
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/deals/{deal_id}/stage-changes/{change_id}/undo/',
    pathParameters: Object.freeze({ ...deal, change_id: changeId }), query: {},
  },
  {
    operationId: 'crm_sales_deal_follow_up', method: /** @type {const} */ ('PUT'),
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/deals/{deal_id}/follow-up/',
    pathParameters: deal, query: {},
  },
]);

export const sourceOnlyThirteenOperations = Object.freeze([
  ...reviewedOperations, ...sourceOnlySalesWriteOperations,
]);

// Recorded only after offline schema/method/path/body/response review.
// Source-only digest; not imported by any deployed runtime route.
export const proposedS2b1aSha256 = '05090b53dc2a9456393dbdbe2982da0f8318b7e6b45d0cf7780ed70bdabf8c80';

// A review promoted this exact, unchanged v3 source digest ONLY to
// the three-flag, integration-only PRODUCT route. Never infer a production or
// browser-user approval from a copied hash, nor compute it dynamically.
export const approvedS2b2aSha256 = '05090b53dc2a9456393dbdbe2982da0f8318b7e6b45d0cf7780ed70bdabf8c80';
