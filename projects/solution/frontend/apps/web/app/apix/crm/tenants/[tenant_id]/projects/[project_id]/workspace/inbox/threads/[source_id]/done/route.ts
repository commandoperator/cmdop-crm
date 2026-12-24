import { uuid } from "../../../../../../../../../_shared/private-read.mjs";
import { writePrivate } from "../../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

// One conversation is done up to the newest message the person saw, or comes back. It changes the CRM's own queues
// only; the mailbox is not touched. Django checks the mail grant and that such a message was listed.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const tenant = tenant_id.toLowerCase();
  const project = project_id.toLowerCase();
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/done/`;
  return writePrivate(request, [tenant, project, source], path, "Inbox", ["done:flag", "seen:text"], "Refresh the list.",
    result => uuid.test(result?.sourceId) && result.sourceId === source && typeof result.done === "boolean"
      ? { sourceId: source, done: result.done } : null, { signedStages: true });
}
