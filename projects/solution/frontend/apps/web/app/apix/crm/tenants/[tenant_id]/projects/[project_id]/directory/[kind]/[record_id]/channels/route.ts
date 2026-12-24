import { privateHead, readPrivate } from "../../../../../../../../_shared/private-read.mjs";
import { writePrivate } from "../../../../../../../../_shared/private-write.mjs";
import { contactChannels } from "../../../../../../../../_shared/directory-card.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string };

export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  if (params.kind !== "contact") return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const contact = params.record_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/${contact}/channels/`;
  return readPrivate(request, [tenant, project, contact], path, "Directory", body => contactChannels(body, contact));
}

// Add an address or a phone. Django reads the value, checks the grant and keeps who added it.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  if (params.kind !== "contact") return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const contact = params.record_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/${contact}/channels/`;
  return writePrivate(request, [tenant, project, contact], path, "People", ["commandId", "kind:text", "value:text"],
    "It is already on this card.", result => contactChannels(result, contact),
    { signedStages: true, maxBytes: 2048, invalid: "This is not an address or a phone number we can read." });
}

export const HEAD = privateHead;
