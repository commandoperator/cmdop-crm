import { writePrivate } from "../../../../../../_shared/private-write.mjs";
import { privateHead, readPrivate } from "../../../../../../_shared/private-read.mjs";
import { KINDS, directoryCard, directoryPage } from "../../../../../../_shared/directory-card.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string };
type Page = { records?: unknown; nextCursor?: unknown };

// Contacts or Companies of one project, 25 per page by name. By name: search/route.ts.
export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const kind = params.kind;
  if (!KINDS.has(kind)) return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/${kind}/`;
  return readPrivate(request, [tenant, project], path, "Directory", (body: Page | null, after: string | null) => {
    return directoryPage(body, kind, after);
  }, { after: true, fixed: { limit: "25" } });
}

// Add a person or a company by hand: a name, nothing else. Django checks the grant and keeps who added it.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const kind = params.kind;
  if (!KINDS.has(kind)) return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  return writePrivate(request, [tenant, project], `/apix/crm/tenants/${tenant}/projects/${project}/directory/${kind}/`, "People", ["commandId", "name:text"],
    "This request was already used for something else.", result => directoryCard(result, kind),
    { signedStages: true, maxBytes: 2048, invalid: "This name cannot be saved." });
}

export const HEAD = privateHead;
