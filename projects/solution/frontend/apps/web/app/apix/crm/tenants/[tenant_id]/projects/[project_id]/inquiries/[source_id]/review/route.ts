import { uuid } from "../../../../../../../_shared/private-read.mjs";
import { repliesOn, writePrivate } from "../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

const MAX_BODY_CHARS = 4000;
const MAX_RECIPIENTS = 50;
const email = /^[^\s@]+@[^\s@]+$/;
const addresses = (value: unknown, min: number) => Array.isArray(value) && value.length >= min && value.length <= MAX_RECIPIENTS
  && value.every(item => typeof item === "string" && item.length <= 254 && email.test(item));

// Present one exact reply for Review. Django checks Review authority, the host's assignment and the pinned revision,
// and issues a 60-second ticket; this host forwards exactly `revisionId` and `requestId` and returns only the
// reviewed fields.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant_id}/projects/${project_id}/inquiries/${source}/review/`;
  return writePrivate(request, [tenant_id, project_id, source], path, "Review", ["revisionId", "requestId"],
    "This draft is unavailable for Review.", (result, sent) => {
      const draft = result?.draft;
      if (result?.sourceId !== source || typeof result.ticketId !== "string" || !uuid.test(result.ticketId)
          || typeof result.expiresAt !== "string" || Number.isNaN(Date.parse(result.expiresAt))
          || typeof draft?.revisionId !== "string" || draft.revisionId.toLowerCase() !== sent.revisionId
          || !Number.isSafeInteger(draft.number) || draft.number < 1
          || typeof draft.sender !== "string" || draft.sender.length > 254 || !email.test(draft.sender)
          || !addresses(draft.to, 1) || !addresses(draft.cc, 0) || !addresses(draft.bcc, 0)
          || typeof draft.subject !== "string" || draft.subject.length > 500
          || typeof draft.body !== "string" || [...draft.body].length > MAX_BODY_CHARS) return null;
      return {
        sourceId: source, ticketId: result.ticketId.toLowerCase(), expiresAt: result.expiresAt,
        draft: { revisionId: sent.revisionId, number: draft.number, sender: draft.sender, to: draft.to, cc: draft.cc,
                 bcc: draft.bcc, subject: draft.subject, body: draft.body },
      };
    }, { signedStages: repliesOn(), timeoutMs: 15000 });
}
