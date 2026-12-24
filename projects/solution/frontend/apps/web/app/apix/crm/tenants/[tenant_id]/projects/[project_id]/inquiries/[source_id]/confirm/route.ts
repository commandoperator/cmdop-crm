import { uuid } from "../../../../../../../_shared/private-read.mjs";
import { repliesOn, writePrivate } from "../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };
const states = new Set(["queued", "canceled", "claimed", "pending_provider", "held", "sent"]);

// Confirm one presented review. Django consumes the ticket and records at most one local send intent; a repeat
// returns the same intent. This host forwards exactly `revisionId` and `ticketId`.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant_id}/projects/${project_id}/inquiries/${source}/confirm/`;
  return writePrivate(request, [tenant_id, project_id, source], path, "Confirmation", ["revisionId", "ticketId"],
    "This review can no longer be confirmed.", result => {
      if (result?.sourceId !== source || typeof result.intentId !== "string" || !uuid.test(result.intentId)
          || !states.has(result.state)) return null;
      return { sourceId: source, intentId: result.intentId.toLowerCase(), state: result.state };
    }, { signedStages: repliesOn(), timeoutMs: 15000 });
}
