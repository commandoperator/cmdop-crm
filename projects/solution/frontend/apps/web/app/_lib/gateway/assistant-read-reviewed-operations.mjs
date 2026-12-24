/**
 * four independently named, source-reviewed Assistant GETs.
 *
 * This is not a general CRM BFF or a public OAuth/MCP path. The current eight
 * Django-CFG reviewed GETs stay frozen at digest 606dea8c... independently.
 * This literal twelve-op manifest is used ONLY by a separate integration-only
 * triple-default-off read gate in that same physical Next handler.
 *
 * Django remains the sole auth/assistant_use/thread+run authority. The strict
 * proxy here is not the current browser's grant.
 */
import { reviewedOperations } from './reviewed-operations.ts';

const uuid=Object.freeze({type:'string',format:'uuid'});
const root=Object.freeze({tenant_id:uuid,project_id:uuid});

export const sourceOnlyAssistantReadOperations=Object.freeze([
  Object.freeze({
    operationId:'crm_assistant_access',method:/** @type {const} */('GET'),
    path:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/assistant/access/',
    pathParameters:root,query:{},
  }),
  Object.freeze({
    operationId:'crm_assistant_threads',method:/** @type {const} */('GET'),
    path:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/assistant/threads/',
    pathParameters:root,query:{},
  }),
  Object.freeze({
    operationId:'crm_assistant_thread',method:/** @type {const} */('GET'),
    path:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/assistant/threads/{thread_id}/',
    pathParameters:Object.freeze({...root,thread_id:uuid}),query:{},
  }),
  Object.freeze({
    operationId:'crm_assistant_events',method:/** @type {const} */('GET'),
    path:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/assistant/runs/{run_id}/events/',
    pathParameters:Object.freeze({...root,run_id:uuid}),
    query:Object.freeze({after:Object.freeze({required:true,schema:Object.freeze({
      type:'integer',minimum:0,maximum:999999999,
    })})}),
  }),
]);

export const sourceOnlyTwelveAssistantReadOperations=Object.freeze([
  ...reviewedOperations,...sourceOnlyAssistantReadOperations,
]);

// Promoted only after exact source OpenAPI, body caps, scope, method, query,
// error and both-profile negative tests. NEVER recompute this approval at
// runtime. Any operation change must break the manifest signature.
export const approvedAC7b1aSha256='082952fa055f01e98f3b3a0dcb429b2fbed4afda45fda26f868f6e32fc3e1b71';
