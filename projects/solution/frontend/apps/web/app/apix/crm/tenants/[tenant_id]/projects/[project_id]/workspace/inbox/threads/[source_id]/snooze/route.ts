import { uuid } from "../../../../../../../../../_shared/private-read.mjs";
import { writePrivate } from "../../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

// One conversation is put off until a later day, or comes back sooner with a newer message. It changes the CRM's own queues only; the
// mailbox is not touched. Django checks the mail grant, the day and that such a message was listed. Bringing it back is ../done.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const tenant = tenant_id.toLowerCase();
  const project = project_id.toLowerCase();
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/snooze/`;
  return writePrivate(request, [tenant, project, source], path, "Inbox", ["day:day", "seen:text"], "Refresh the list.",
    (result, sent) => uuid.test(result?.sourceId) && result.sourceId === source && (result.wakeOn === null || result.wakeOn === sent.day)
      ? { sourceId: source, wakeOn: result.wakeOn } : null, { signedStages: true });
}
