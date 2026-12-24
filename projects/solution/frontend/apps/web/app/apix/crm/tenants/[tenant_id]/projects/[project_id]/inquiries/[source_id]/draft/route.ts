import { privateHead, readPrivate, uuid } from "../../../../../../../_shared/private-read.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };
type Draft = { revisionId?: unknown; number?: unknown; sender?: unknown; body?: unknown };
type DraftPayload = { sourceId?: unknown; state?: unknown; draft?: Draft };

const MAX_BODY_CHARS = 4000;
const email = /^[^\s@]+@[^\s@]+$/;

// The exact unsent reply of one inquiry. Django checks Review authority and the pinned revision; this host
// forwards only `revision_id` and returns only the four draft fields, never recipients.
export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant_id}/projects/${project_id}/inquiries/${source}/draft/`;
  return readPrivate(request, [tenant_id, project_id, source], path, "Draft",
    (result: DraftPayload | null, _after: string | null, revision: string | null) => {
      if (result?.sourceId !== source) return null;
      if (result.state === "unavailable") return { sourceId: source, state: result.state };
      const draft = result.draft;
      if (result.state !== "ready" || typeof draft?.revisionId !== "string" || !uuid.test(draft.revisionId)
          || (revision !== null && draft.revisionId.toLowerCase() !== revision)
          || !Number.isSafeInteger(draft.number) || (draft.number as number) < 1
          || typeof draft.sender !== "string" || draft.sender.length > 254 || !email.test(draft.sender)
          || typeof draft.body !== "string" || [...draft.body].length > MAX_BODY_CHARS) return null;
      return { sourceId: source, state: "ready", draft: {
        revisionId: draft.revisionId.toLowerCase(), number: draft.number, sender: draft.sender, body: draft.body } };
    }, { revision: true });
}

export const HEAD = privateHead;
