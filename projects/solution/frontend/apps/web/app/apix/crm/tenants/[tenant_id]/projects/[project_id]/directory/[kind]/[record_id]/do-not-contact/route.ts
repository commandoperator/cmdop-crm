import { contactChannels } from "../../../../../../../../_shared/directory-card.mjs";
import { writePrivate } from "../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string };

// "Do not contact" by hand, or one's own mark taken back. A mark that came from elsewhere stays: Django refuses.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  if (params.kind !== "contact") return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const [tenant, project, contact] = [params.tenant_id, params.project_id, params.record_id].map(id => id.toLowerCase()) as [string, string, string];
  return writePrivate(request, [tenant, project, contact], `/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/${contact}/do-not-contact/`,
    "People", ["commandId", "blocked:flag"], "This request was already used for something else.", (result, sent) => {
      const page = contactChannels(result, contact);
      return page?.doNotContact === sent.blocked ? page : null;
    }, { signedStages: true, inUse: { not_yours: "This mark is not yours to take back." } });
}
