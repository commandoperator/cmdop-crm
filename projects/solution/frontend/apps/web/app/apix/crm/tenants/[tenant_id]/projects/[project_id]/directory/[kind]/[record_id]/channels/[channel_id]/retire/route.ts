import { contactChannels } from "../../../../../../../../../../_shared/directory-card.mjs";
import { writePrivate } from "../../../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string; channel_id: string };

// Take one address or phone off the card at its exact revision. Nothing is deleted; Django keeps who did it.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  if (params.kind !== "contact") return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const contact = params.record_id.toLowerCase();
  const channel = params.channel_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/${contact}/channels/${channel}/retire/`;
  return writePrivate(request, [tenant, project, contact, channel], path, "People", ["commandId", "expectedRevision:count"],
    "This card changed. Look at it again.", result => contactChannels(result, contact), { signedStages: true });
}
