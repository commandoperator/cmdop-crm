/**
 * Maps four independently selected Django Assistant
 * operations to their actual generated Orval URL and Zod result schema.
 * This intentionally has NO fetch, JWT, browser route or App import.
 * Today the current eight-GET strict Next manifest denies all four of these
 * paths. A route must separately admit actual product ingress + negative tests.
 * Never change a global API origin to make this source candidate work.
 */
import {
  getCrmAssistantAccessUrl, getCrmAssistantThreadsUrl,
  getCrmAssistantThreadUrl, getCrmAssistantEventsUrl,
} from '../_lib/api/generated/endpoints/crm/crm';
import { AssistantAccess } from '../_lib/api/generated/models/assistantAccess.zod';
import { AssistantThreadList } from '../_lib/api/generated/models/assistantThreadList.zod';
import { AssistantThread } from '../_lib/api/generated/models/assistantThread.zod';
import { AssistantEventPage } from '../_lib/api/generated/models/assistantEventPage.zod';

export type AssistantReadCandidateScope = Readonly<{
  tenantId: string; projectId: string;
}>;
export type AssistantReadCandidateRequest =
  | Readonly<{ operation: 'access' | 'threads' }>
  | Readonly<{ operation: 'thread'; threadId: string }>
  | Readonly<{ operation: 'events'; runId: string; after: number }>;

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;

export function describeSourceOnlyAssistantRead(scope: AssistantReadCandidateScope,
  request: AssistantReadCandidateRequest) {
  if (!UUID.test(scope.tenantId) || !UUID.test(scope.projectId)) return null;
  const options = Object.freeze({
    method: 'GET' as const, cache: 'no-store' as const,
    validation: 'strict' as const, expectedStatus: 200 as const,
  });
  switch (request.operation) {
    case 'access':
      return Object.freeze({
        operationId: 'crm_assistant_access' as const,
        path: '/api' + getCrmAssistantAccessUrl(scope.tenantId, scope.projectId),
        schema: AssistantAccess, options,
      });
    case 'threads':
      return Object.freeze({
        operationId: 'crm_assistant_threads' as const,
        path: '/api' + getCrmAssistantThreadsUrl(scope.tenantId, scope.projectId),
        schema: AssistantThreadList, options,
      });
    case 'thread':
      if (!UUID.test(request.threadId)) return null;
      return Object.freeze({
        operationId: 'crm_assistant_thread' as const,
        path: '/api' + getCrmAssistantThreadUrl(scope.tenantId, scope.projectId, request.threadId),
        schema: AssistantThread, options,
      });
    case 'events':
      if (!UUID.test(request.runId) || !Number.isSafeInteger(request.after) ||
          request.after < 0 || request.after > 999999999) return null;
      return Object.freeze({
        operationId: 'crm_assistant_events' as const,
        path: '/api' + getCrmAssistantEventsUrl(scope.tenantId, scope.projectId,
          request.runId, { after: request.after }),
        schema: AssistantEventPage, options,
      });
  }
}
