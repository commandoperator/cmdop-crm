import { privateHead, readPrivate } from "../../../../../../../_shared/private-read.mjs";
import { threadPage, type Page } from "../../../../../../../_shared/thread-page.ts";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string };
export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/`;
  return readPrivate(request, [tenant, project], path, "Inbox", (body: Page | null) =>
    threadPage(body, tenant, project), { after: true });
}

export const HEAD = privateHead;
