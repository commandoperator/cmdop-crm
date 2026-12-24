import { KINDS } from "../../../../../../../../_shared/directory-card.mjs";
import { writePrivate } from "../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string };

// Take one person or company out of this project's People, or bring it back. Django checks the grant and refuses a
// person in an open deal or one who asked not to be contacted; nothing is deleted. The answer is rebuilt from the state asked for and the record in the address.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const record = params.record_id.toLowerCase();
  const kind = params.kind;
  if (!KINDS.has(kind)) return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/${kind}/${record}/presence/`;
  return writePrivate(request, [tenant, project, record], path, "People", ["commandId", "present:flag"],
    "This request was already used for something else.", (result, sent) => {
      if (result?.id !== record || result.kind !== kind || typeof result.name !== "string" || result.name.length > 255
          || result.present !== sent.present || !Number.isSafeInteger(result.projectVersion) || result.projectVersion < 1) return null;
      return { id: record, kind, name: result.name, present: result.present, projectVersion: result.projectVersion };
    }, { signedStages: true, inUse: {
      open_deal: "This person is in an open deal.", do_not_contact: "This person asked not to be contacted." } });
}
