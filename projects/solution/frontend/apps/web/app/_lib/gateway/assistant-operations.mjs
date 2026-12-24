/**
 * The assistant of one deployment: five reads and three commands with a digest of their own.
 * `ask` starts an answer, `stop` ends it, `decide` allows or denies one read the assistant asked for. None of them changes a
 * record, a mail or a setting; Django owns the person's grant, the conversation, the receipt and the limits.
 */
import { sourceOnlyAssistantReadOperations } from './assistant-read-reviewed-operations.mjs';

const uuid = Object.freeze({ type: 'string', format: 'uuid' });
const root = Object.freeze({ tenant_id: uuid, project_id: uuid });
const path = '/apix/crm/tenants/{tenant_id}/projects/{project_id}/assistant/';
const command = (operationId, tail, pathParameters = root) => Object.freeze({
  operationId, method: /** @type {const} */ ('POST'), path: path + tail, pathParameters, query: {},
});
const run = Object.freeze({ ...root, run_id: uuid });

export const assistantOperations = Object.freeze([
  ...sourceOnlyAssistantReadOperations,
  // One proposal of the person's own, to read before they use it themselves. Nothing applies it.
  Object.freeze({ operationId: 'crm_assistant_proposal', method: /** @type {const} */ ('GET'), path: path + 'proposals/{proposal_id}/',
    pathParameters: Object.freeze({ ...root, proposal_id: uuid }), query: {} }),
  command('crm_assistant_ask', 'threads/'),
  command('crm_assistant_stop', 'runs/{run_id}/stop/', run),
  command('crm_assistant_decide', 'runs/{run_id}/decide/', run),
]);
// Pinned by the reviewer; a changed operation no longer matches it.
export const approvedAssistantSha256 = '9938207f473e48a35c95560bcd3f3833112c63fe0034ac77527d79560b43f286';

const prefix = /^\/api\/apix\/crm\/tenants\/[^/]+\/projects\/[^/]+\/assistant\//;
export const isAssistantPath = pathname => prefix.test(pathname);
/** Off unless a production deployment sets the exact word. The switch grants nobody a right. */
export const assistantAdmitted = (env = process.env) => env.CRM_WEB_STAGE === 'production' && env.CRM_WEB_ASSISTANT === 'enabled';
