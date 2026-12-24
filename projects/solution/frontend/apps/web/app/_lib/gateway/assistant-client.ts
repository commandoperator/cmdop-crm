/** The assistant's eight requests through the closed /api route (assistant-operations.mjs). URL and shapes stay the generated ones. */
import { djangoFetch } from '@djangocfg/api';
import {
  getCrmAssistantAccessUrl, getCrmAssistantAskUrl, getCrmAssistantDecideUrl, getCrmAssistantEventsUrl, getCrmAssistantProposalUrl, getCrmAssistantStopUrl,
  getCrmAssistantThreadUrl, getCrmAssistantThreadsUrl,
} from '../api/generated/endpoints/crm/crm';
import { AssistantAccess } from '../api/generated/models/assistantAccess.zod';
import type { AssistantAsk } from '../api/generated/models/assistantAsk.zod';
import type { AssistantDecide } from '../api/generated/models/assistantDecide.zod';
import { AssistantEventPage } from '../api/generated/models/assistantEventPage.zod';
import { AssistantProposal } from '../api/generated/models/assistantProposal.zod';
import { AssistantRun } from '../api/generated/models/assistantRun.zod';
import type { AssistantStop } from '../api/generated/models/assistantStop.zod';
import { AssistantThread } from '../api/generated/models/assistantThread.zod';
import { AssistantThreadList } from '../api/generated/models/assistantThreadList.zod';

const read = { method: 'GET', origin: undefined, validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const command = (body: AssistantAsk | AssistantStop | AssistantDecide) => ({ ...read, method: 'POST', schema: AssistantRun,
  // The write boundary answers 406 to a request that does not ask for JSON.
  headers: { Accept: 'application/json', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export function assistantClient(tenantId: string, projectId: string) {
  return {
    access: () => djangoFetch<AssistantAccess>(`/api${getCrmAssistantAccessUrl(tenantId, projectId)}`, { ...read, schema: AssistantAccess }),
    threads: () => djangoFetch<AssistantThreadList>(`/api${getCrmAssistantThreadsUrl(tenantId, projectId)}`, { ...read, schema: AssistantThreadList }),
    thread: (id: string) => djangoFetch<AssistantThread>(`/api${getCrmAssistantThreadUrl(tenantId, projectId, id)}`, { ...read, schema: AssistantThread }),
    events: (id: string, after: number) => djangoFetch<AssistantEventPage>(
      `/api${getCrmAssistantEventsUrl(tenantId, projectId, id, { after })}`, { ...read, schema: AssistantEventPage }),
    proposal: (id: string) => djangoFetch<AssistantProposal>(`/api${getCrmAssistantProposalUrl(tenantId, projectId, id)}`, { ...read, schema: AssistantProposal }),
    ask: (body: AssistantAsk) => djangoFetch<AssistantRun>(`/api${getCrmAssistantAskUrl(tenantId, projectId)}`, command(body)),
    stop: (id: string, body: AssistantStop) => djangoFetch<AssistantRun>(`/api${getCrmAssistantStopUrl(tenantId, projectId, id)}`, command(body)),
    decide: (id: string, body: AssistantDecide) => djangoFetch<AssistantRun>(`/api${getCrmAssistantDecideUrl(tenantId, projectId, id)}`, command(body)),
  };
}
