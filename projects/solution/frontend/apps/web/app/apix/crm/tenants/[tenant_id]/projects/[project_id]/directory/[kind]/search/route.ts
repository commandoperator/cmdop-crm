import { KINDS, directoryPage } from "../../../../../../../_shared/directory-card.mjs";
import { writePrivate } from "../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string };

// It only reads. A name goes in the body: an address stands in the logs of every server on the way.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const kind = params.kind;
  if (!KINDS.has(kind)) return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  return writePrivate(request, [tenant, project], `/apix/crm/tenants/${tenant}/projects/${project}/directory/${kind}/search/`, "Directory",
    ["search:text", "after:person"], "Refresh the list.", (result, sent) => directoryPage(result, kind, sent.after), { signedStages: true, maxBytes: 2048 });
}
