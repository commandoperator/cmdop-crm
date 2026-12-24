import { uuid } from "../../../../../../../../../_shared/private-read.mjs";
import { repliesOn, writePrivate } from "../../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

// What the person reads in place of the composer.
const refused = {
  off: "Replies are off for this mailbox.",
  paused: "Replies are paused. Nothing can be sent right now.",
  answered: "The last message here is yours. There is nothing to answer.",
  on_its_way: "Your answer to this message is on its way.",
  not_in_people: "Add the sender to People first, then you can answer.",
  do_not_contact: "They asked not to be contacted. Nothing can be sent to this address.",
  consent_unknown: "A sign that they do not want to be contacted waits for a decision in People.",
  unavailable: "This message cannot be answered from here right now.",
};

// Open one conversation for a reply. The request names only the conversation; Django reads the live
// message, decides whether it may be answered and returns the source that drafts, review and sending belong to.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const tenant = tenant_id.toLowerCase(), project = project_id.toLowerCase(), source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/reply/`;
  return writePrivate(request, [tenant, project, source], path, "Reply", [], "This conversation changed elsewhere.",
    result => result?.sourceId === source && typeof result.replySourceId === "string" && uuid.test(result.replySourceId)
      ? { sourceId: source, replySourceId: result.replySourceId.toLowerCase() } : null,
    { signedStages: repliesOn(), inUse: refused, timeoutMs: 15000 });
}
