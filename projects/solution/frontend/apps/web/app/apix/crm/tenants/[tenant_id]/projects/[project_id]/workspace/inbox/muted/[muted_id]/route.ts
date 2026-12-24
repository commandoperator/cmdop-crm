import { writePrivate } from "../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; muted_id: string };

// Take one address off the muted list of Settings.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const [tenant, project, muted] = [params.tenant_id, params.project_id, params.muted_id].map(id => id.toLowerCase()) as [string, string, string];
  return writePrivate(request, [tenant, project, muted], `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/muted/${muted}/`, "Settings",
    ["muted:flag"], "Refresh the list.", (result, sent) => sent.muted === false && result?.id === muted && result.muted === false ? { id: muted, muted: false } : null,
    { signedStages: true, invalid: "An address is muted from its conversation." });
}
