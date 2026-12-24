import { privateHead, readPrivate } from "../../../../../../../../_shared/private-read.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string; intent_id: string };
const states = new Set(["queued", "canceled", "claimed", "pending_provider", "held", "sent"]);
const reasons = new Set(["observed", "they_wrote"]);
const observed = new Set(["accepted", "unknown", "transmitted"]);
const instant = (value: unknown) => typeof value === "string" && !Number.isNaN(Date.parse(value));

// The local evidence for one exact send intent. Django checks the receipt grant on the original route.
export async function GET(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id, intent_id } = await context.params;
  const source = source_id.toLowerCase();
  const intent = intent_id.toLowerCase();
  const path = `/apix/crm/tenants/${tenant_id}/projects/${project_id}/inquiries/${source}/receipts/${intent}/`;
  return readPrivate(request, [tenant_id, project_id, source, intent], path, "Receipt", result => {
    const provider = result?.provider;
    if (result?.sourceId !== source || result.intentId !== intent || !states.has(result.state)
        || !instant(result.recordedAt) || typeof result.conflict !== "boolean") return null;
    if (provider?.state === "unobserved") {
      if (Object.keys(provider).length !== 1) return null;
    } else if (!observed.has(provider?.state) || !instant(provider.observedAt)) return null;
    return { sourceId: source, intentId: intent, state: result.state, recordedAt: result.recordedAt,
             provider: provider.state === "unobserved" ? { state: "unobserved" } : { state: provider.state, observedAt: provider.observedAt },
             conflict: result.conflict, consent: reasons.has(result.consent) ? result.consent : "none" };
  });
}

export const HEAD = privateHead;
