import { privateHead, readPrivate } from "../../../../../../../_shared/private-read.mjs";
import { writePrivate } from "../../../../../../../_shared/private-write.mjs";
import { KINDS, directoryCard } from "../../../../../../../_shared/directory-card.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string };

// One visible record of this project; foreign, unbound and missing records share the neutral 403.
export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const record = params.record_id.toLowerCase();
  const kind = params.kind;
  if (!KINDS.has(kind)) return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/${kind}/${record}/`;
  return readPrivate(request, [tenant, project, record], path, "Directory", (body: unknown) => {
    const card = directoryCard(body, kind);
    return card?.id === record ? card : null;
  });
}

// Correct the name. It is one name for the organization's every project; Django keeps the earlier one.
export async function PUT(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const record = params.record_id.toLowerCase();
  const kind = params.kind;
  if (!KINDS.has(kind)) return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/${kind}/${record}/`;
  return writePrivate(request, [tenant, project, record], path, "People", ["commandId", "expectedVersion:count", "name:text"],
    "This record changed. Look at it again.", (result) => {
      const card = directoryCard(result, kind);
      return card?.id === record ? card : null;
    }, { signedStages: true, method: "PUT", maxBytes: 2048, invalid: "This name cannot be saved." });
}

export const HEAD = privateHead;
