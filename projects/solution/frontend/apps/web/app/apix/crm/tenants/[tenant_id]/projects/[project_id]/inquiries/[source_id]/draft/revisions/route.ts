import { uuid } from "../../../../../../../../_shared/private-read.mjs";
import { repliesOn, writePrivate } from "../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

// At most 4000 characters, each at most 12 bytes when JSON-escaped, plus the two other keys.
const MAX_BYTES = 1024 + 12 * 4000;

// Save what the person typed as the next revision of one reply. Django re-reads the live thread through the review
// host, checks prepare authority and the expected revision number, and records the revision; a retry with the same
// `operationId` and text returns the same revision. This host forwards exactly the three fields and returns only the
// new revision's id and number.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant_id}/projects/${project_id}/inquiries/${source}/draft/revisions/`;
  return writePrivate(request, [tenant_id, project_id, source], path, "Draft",
    ["operationId", "expectedNumber:count", "body:text"], "This draft changed elsewhere.", (result, sent) => {
      const draft = result?.draft;
      if (result?.sourceId !== source || typeof draft?.revisionId !== "string" || !uuid.test(draft.revisionId)
          || draft.number !== sent.expectedNumber + 1) return null;
      return { sourceId: source, draft: { revisionId: draft.revisionId.toLowerCase(), number: draft.number } };
    }, { maxBytes: MAX_BYTES, signedStages: repliesOn(), timeoutMs: 15000 });
}
