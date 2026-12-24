import { uuid } from "../../../../../../../../../_shared/private-read.mjs";
import { writePrivate } from "../../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

// Add the sender of one mail conversation to People of this project (production-mail-desk phase 2). Django takes
// the name and address from the stored thread, checks the create and channel grants, and returns the same person on
// a repeat. The body stays commandId only. If-Match binds the click to the displayed sender.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const tenant = tenant_id.toLowerCase();
  const project = project_id.toLowerCase();
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/sender/`;
  return writePrivate(request, [tenant, project, source], path, "People", ["commandId"],
    "This conversation has no sender address.", result => {
      if (result?.sourceId !== source || typeof result.contactId !== "string" || !uuid.test(result.contactId)
          || typeof result.created !== "boolean") return null;
      return { sourceId: source, contactId: result.contactId.toLowerCase(), created: result.created };
    }, { signedStages: true, senderMatch: true });
}
