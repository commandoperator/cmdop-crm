/**
 * CRM product-owned, independently reviewed subset of the generated OpenAPI.
 * Exactly eight private GET reads; five Sales reads were added later. Imported by one exact reviewed Next route;
 * does not grant authorization without the Django JWT/project checks.
 * Never recompute approvedSha256 at module startup from generated metadata:
 * an upstream operation or parameter change must break the frozen review.
 * Changing one needs an independent review and a new digest.
 */
import type { ReviewedOperation } from '@djangocfg/nextjs/api-proxy';

export const reviewedOperations = [
  {
    operationId: 'crm_directory_access',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/directory-access/',
    pathParameters: {
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {},
  },
  {
    operationId: 'crm_workspace_inbox_access',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/workspace/inbox/',
    pathParameters: {
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {},
  },
  {
    operationId: 'crm_workspace_obligations',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/workspace/obligations/',
    pathParameters: {
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {},
  },
  // Independently reviewed CRM Sales reads only. Five Sales writes stay
  // DENIED until an explicit command admission with JWT, Origin, and 409 replay.
  {
    operationId: 'crm_sales_access',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/access/',
    pathParameters: {
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {},
  },
  {
    operationId: 'crm_sales_lead',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/{lead_id}/',
    pathParameters: {
      lead_id: { type: 'string', format: 'uuid' },
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {},
  },
  {
    operationId: 'crm_sales_deal',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/deals/{deal_id}/',
    pathParameters: {
      deal_id: { type: 'string', format: 'uuid' },
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {},
  },
  {
    operationId: 'crm_sales_leads',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/',
    pathParameters: {
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {
      after: { required: false, schema: { type: 'string', format: 'uuid' } },
      limit: { required: false, schema: { type: 'integer', minimum: 1, maximum: 50 } },
      status: { required: false, schema: { type: 'string', enum: ['new', 'contacted', 'qualified', 'not_now', 'spam', 'converted'] } },
    },
  },
  {
    operationId: 'crm_sales_board',
    method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/board/',
    pathParameters: {
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    // Dynamic pipeline selectors are not allowed in this static reviewed list.
    query: {},
  },
] as const satisfies readonly ReviewedOperation[];

// Independently pinned after code + OpenAPI review under django-cfg 2.4.204,
// @djangocfg/nextjs 2.1.713 strict reviewed-policy v3. This is NOT a hash
// recomputed at runtime, and is not an authorization by itself.
export const approvedSha256 = '606dea8c002cf4a590a191b5858f03dcfd8d7ea1291ff3a0ac4fa2a906afd36d' as const;
