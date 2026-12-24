import { privateHead, readPrivate } from "../../../../../../../_shared/private-read.mjs";
import { isOrderedPage } from "../../../../../../../_shared/cursor-page.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string };
type Page = { tenantId?: unknown; projectId?: unknown; viewerId?: unknown; inquiries?: unknown; nextCursor?: unknown };

function inquiryPage(body: Page | null, tenant: string, project: string, after: string | null) {
  if (body?.tenantId !== tenant || body.projectId !== project || typeof body.viewerId !== "string"
      || !body.viewerId.trim() || body.viewerId.length > 128
      || !isOrderedPage(body.inquiries, "sourceId", after, body.nextCursor)) return null;

  const inquiries = [];
  for (const row of body.inquiries) {
    const state = row.observation;
    if (state !== "complete" && state !== "incomplete" && state !== "stale") return null;
    inquiries.push({ sourceId: row.sourceId, observation: state });
  }
  return { tenantId: tenant, projectId: project, viewerId: body.viewerId, inquiries, nextCursor: body.nextCursor };
}

export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/inquiries/`;
  return readPrivate(request, [tenant, project], path, "Inbox", (body: Page | null, after: string | null) =>
    inquiryPage(body, tenant, project, after), true);
}

export const HEAD = privateHead;
