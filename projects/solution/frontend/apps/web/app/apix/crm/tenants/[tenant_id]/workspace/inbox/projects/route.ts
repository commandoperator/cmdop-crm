import { privateHead, readPrivate } from "../../../../../_shared/private-read.mjs";
import { isOrderedPage } from "../../../../../_shared/cursor-page.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string };
type Page = { tenantId?: unknown; viewerId?: unknown; projects?: unknown; nextCursor?: unknown };

function projectPage(body: Page | null, tenant: string, after: string | null) {
  if (body?.tenantId !== tenant || typeof body.viewerId !== "string" || !body.viewerId.trim()
      || body.viewerId.length > 128 || !isOrderedPage(body.projects, "projectId", after, body.nextCursor)) return null;

  const projects: { projectId: string; displayName: string | null; mailConnected: boolean }[] = [];
  for (const item of body.projects) {
    const id = item.projectId;
    const name = item.displayName;
    if (name !== null && (typeof name !== "string" || !name.length || [...name].length > 160)) return null;
    if (typeof item.mailConnected !== "boolean") return null;
    projects.push({ projectId: id, displayName: name, mailConnected: item.mailConnected });
  }
  return { tenantId: tenant, viewerId: body.viewerId, projects, nextCursor: body.nextCursor };
}

export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const tenant = (await context.params).tenant_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/workspace/inbox/projects/`;
  return readPrivate(request, [tenant], path, "Workspace", (body: Page | null, after: string | null) =>
    projectPage(body, tenant, after), true);
}

export const HEAD = privateHead;
