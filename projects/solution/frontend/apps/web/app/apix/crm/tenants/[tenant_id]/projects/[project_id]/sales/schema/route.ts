import { projectSettingsRead } from "../../../../../../../../_lib/gateway/settings-read-projection.mjs";
import { privateHead, readPrivate } from "../../../../../../_shared/private-read.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string };

// Settings: stages, choices, lead sources and their changes. Django checks the Sales grant and leaves out what the viewer may not see;
// the projection lets only known fields of this project pass, and no address.
export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenantId = params.tenant_id.toLowerCase();
  const projectId = params.project_id.toLowerCase();
  if (process.env.CRM_WEB_SALES_HOST !== "enabled") return Response.json({ detail: "Not found." }, { status: 404, headers: { "Cache-Control": "private, no-store" } });
  return readPrivate(request, [tenantId, projectId], `/apix/crm/tenants/${tenantId}/projects/${projectId}/sales/schema/`, "Settings",
    (body: { viewerId?: unknown } | null) => projectSettingsRead(body, { tenantId, projectId, viewerId: body?.viewerId }));
}

export const HEAD = privateHead;
