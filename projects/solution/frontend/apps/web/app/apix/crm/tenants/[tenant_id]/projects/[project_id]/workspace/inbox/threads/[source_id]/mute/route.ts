import { writePrivate } from "../../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

// Mail from this conversation's sender needs no answer in this project, or does again. It changes the CRM's own queues only;
// Django takes the address from the stored conversation, never from here.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const [tenant, project, source] = [params.tenant_id, params.project_id, params.source_id].map(id => id.toLowerCase()) as [string, string, string];
  return writePrivate(request, [tenant, project, source], `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/mute/`, "Inbox",
    ["muted:flag", "sure:flag"], "Refresh the list.", (result, sent) => result?.sourceId === source && result.muted === sent.muted ? { sourceId: source, muted: sent.muted } : null,
    { signedStages: true, invalid: "This conversation has no sender to mute.", inUse: {
      person: "This sender is in People.", lead: "This sender has an open lead.", shared: "Many people may write from this address." } });
}
