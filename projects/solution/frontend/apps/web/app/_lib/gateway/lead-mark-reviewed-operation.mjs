/**
 * The one Sales write of a production deployment (`Deploy.lead_marks` in Django, CRM_WEB_LEAD_MARKS here): a person
 * marks a lead answered (`contacted`), not a fit (`not_now`), spam or `new` again. One operation with its own pinned digest; the
 * reviewed reads and the integration-only commands keep theirs. Django owns the grant, the version and the receipt.
 */
import { sourceOnlySalesWriteOperations } from './sales-write-reviewed-candidate.mjs';

export const leadMarks = Object.freeze(['new', 'contacted', 'not_now', 'spam']);
export const leadMarkOperations = Object.freeze(
  sourceOnlySalesWriteOperations.filter(operation => operation.operationId === 'crm_sales_lead_status'));
export const approvedLeadMarkSha256 = 'b3ecfc96a1e814253d58379f4ac5179c739b8833bc7885b47488ed0f4124e1b4';

const path = /^\/api\/apix\/crm\/tenants\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/sales\/leads\/[0-9a-f-]{36}\/status\/?$/;
/** Off unless a production deployment sets both exact values. A switch grants nobody a right. */
export function leadMarkAdmitted(request, env = process.env) {
  return env.CRM_WEB_STAGE === 'production' && env.CRM_WEB_SALES_HOST === 'enabled' &&
    env.CRM_WEB_LEAD_MARKS === 'enabled' && request.method === 'POST' && path.test(new URL(request.url).pathname);
}
