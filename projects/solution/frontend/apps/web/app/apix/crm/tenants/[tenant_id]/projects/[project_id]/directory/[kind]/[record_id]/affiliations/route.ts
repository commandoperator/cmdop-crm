import { privateHead, readPrivate } from "../../../../../../../../_shared/private-read.mjs";
import { isOrderedPage } from "../../../../../../../../_shared/cursor-page.mjs";
import { KINDS, OTHER, directoryCard } from "../../../../../../../../_shared/directory-card.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; kind: string; record_id: string };
type Page = { records?: unknown; nextCursor?: unknown };

// Records on the other side of this record's active affiliations in the project, 25 per page.
export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const tenant = params.tenant_id.toLowerCase();
  const project = params.project_id.toLowerCase();
  const record = params.record_id.toLowerCase();
  const kind = params.kind;
  if (!KINDS.has(kind)) return Response.json({ detail: "Not found." }, { status: 404,
    headers: { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" } });
  const other = OTHER[kind as "contact" | "company"];
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/${kind}/${record}/affiliations/`;
  return readPrivate(request, [tenant, project, record], path, "Directory", (body: Page | null, after: string | null) => {
    const rows = body?.records;
    if (!isOrderedPage(rows, "id", after, body?.nextCursor)) return null;
    const records = [];
    for (const row of rows) {
      const card = directoryCard(row, other, true);
      if (!card) return null;
      records.push(card);
    }
    return { records, nextCursor: body?.nextCursor ?? null };
  }, { after: true, fixed: { limit: "25" } });
}

export const HEAD = privateHead;
