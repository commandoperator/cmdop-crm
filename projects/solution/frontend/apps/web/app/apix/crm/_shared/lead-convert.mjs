import { writePrivate } from "./private-write.mjs";

const headers = { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" };
const canonical = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;

/** Off unless the deployment sets all three exact values. A switch grants nobody a right: Django checks it on every call. */
export function leadConvertAdmitted(env = process.env) {
  return env.CRM_WEB_SALES_HOST === "enabled" && env.CRM_WEB_LEAD_MARKS === "enabled" && env.CRM_WEB_LEAD_CONVERT === "enabled";
}

/**
 * Another inquiry of a person joins their open deal. The deal in the answer must be the one that was asked for.
 * @param {Request} request
 * @param {{ tenant_id: string, project_id: string, lead_id: string }} params
 */
export function leadAttachment(request, params) {
  if (!leadConvertAdmitted()) return Response.json({ detail: "Not found." }, { status: 404, headers });
  const [tenant, project, lead] = [params.tenant_id, params.project_id, params.lead_id].map(id => id.toLowerCase());
  return writePrivate(request, [tenant, project, lead], `/apix/crm/tenants/${tenant}/projects/${project}/sales/leads/${lead}/attach/`, "Sales",
    ["commandId", "expectedVersion:count", "contactId", "dealId"], "This inquiry or that deal changed. Look at it again before you link it.",
    (result, sent) => result?.id === lead && result.version === sent.expectedVersion + 1 && result.dealId === sent.dealId && result.status === "converted"
      ? { id: lead, status: result.status, version: result.version, dealId: result.dealId } : null,
    { signedStages: true, maxBytes: 20480, invalid: "This inquiry cannot be linked to that deal." });
}

/**
 * A lead made a contact and a deal (`undo` false), or that taken back. One fixed Django path each.
 * @param {Request} request
 * @param {{ tenant_id: string, project_id: string, lead_id: string }} params
 * @param {boolean} undo
 */
export function leadConversion(request, params, undo) {
  if (!leadConvertAdmitted()) return Response.json({ detail: "Not found." }, { status: 404, headers });
  const [tenant, project, lead] = [params.tenant_id, params.project_id, params.lead_id].map(id => id.toLowerCase());
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/sales/leads/${lead}/convert/${undo ? "undo/" : ""}`;
  const fields = ["commandId", "expectedVersion:count", ...(undo ? [] : ["contactId:person", "pipeline:text", "evidence:text", "followUpOn:day"])];
  return writePrivate(request, [tenant, project, lead], path, "Sales", fields,
    undo ? "Somebody worked on this deal since, or the inquiry changed." : "This inquiry changed. Look at it again before you add it.",
    (result, sent) => {
      const deal = result?.dealId;
      if (result?.id !== lead || result.version !== sent.expectedVersion + 1) return null;
      if (undo ? deal !== null || !["new", "contacted", "qualified", "not_now", "spam"].includes(result.status)
        : typeof deal !== "string" || !canonical.test(deal) || result.status !== "converted") return null;
      return { id: lead, status: result.status, version: result.version, dealId: deal };
    }, { signedStages: true, maxBytes: 20480,
      invalid: undo ? "This cannot be undone." : "Somebody here may already have this email or phone. Look at the inquiry again." });
}
