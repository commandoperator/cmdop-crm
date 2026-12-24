import { privateHead, readPrivate, uuid } from "../../../../../../../_shared/private-read.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };
type ContactPayload = { sourceId?: unknown; state?: unknown; contact?: { id?: unknown; name?: unknown } };

export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const source = source_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant_id}/projects/${project_id}/inquiries/${source}/contact/`;
  return readPrivate(request, [tenant_id, project_id, source], path, "Contact", (result: ContactPayload | null) => {
    if (result?.sourceId !== source) return null;
    if (result.state === "unavailable") return { sourceId: source, state: result.state };
    const card = result.contact;
    if (result.state !== "ready" || typeof card?.id !== "string" || !uuid.test(card.id)
        || typeof card.name !== "string" || !card.name.trim() || [...card.name].length > 255) return null;
    return { sourceId: source, state: "ready", contact: { id: card.id, name: card.name } };
  });
}

export const HEAD = privateHead;
