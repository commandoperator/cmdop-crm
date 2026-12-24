import { writePrivate } from "../../../../../../../../_shared/private-write.mjs";
import { threadPage } from "../../../../../../../../_shared/thread-page.ts";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string };

// It only reads. The words name clients, so they go in the body: an address stands in the logs of every server on the way.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  return writePrivate(request, [tenant, project], `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/search/`, "Inbox",
    ["search:text", "after:person"], "Refresh the list.", result => threadPage(result, tenant, project), { signedStages: true, maxBytes: 2048 });
}
