import { leadConvertAdmitted } from "./lead-convert.mjs";
import { writePrivate } from "./private-write.mjs";

const headers = { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" };
const slug = /^[A-Za-z0-9_-]{1,64}$/;
const outcomes = new Set(["open", "won", "lost"]);
const command = ["commandId", "expectedVersion:count"];
const kinds = {
  stage: { fields: [...command, "stage:text", "evidence:text", "confirmFinal:flag"], path: () => "stage/" },
  undo: { fields: [...command, "evidence:text", "confirmFinal:flag"], path: change => `stage-changes/${change}/undo/` },
  day: { fields: [...command, "on:day"], path: () => "follow-up/", method: /** @type {const} */ ("PUT") },
};

/** Off unless the deployment sets every exact value. A switch grants nobody a right: Django checks it on every call. */
export function dealMovesAdmitted(env = process.env) {
  return leadConvertAdmitted(env) && env.CRM_WEB_DEAL_MOVES === "enabled";
}

/**
 * A deal's stage, the undo of a move, or its next day. One fixed Django path each; Django owns the grant, the version,
 * the receipt and the word that a final stage needs.
 * @param {Request} request
 * @param {{ tenant_id: string, project_id: string, deal_id: string, change_id?: string }} params
 * @param {"stage" | "undo" | "day"} kind
 */
export function dealMove(request, params, kind) {
  const change = params.change_id ?? "";
  if (!dealMovesAdmitted() || (kind === "undo" && !(/^[1-9]\d{0,9}$/.test(change) && Number(change) <= 2147483647)))
    return Response.json({ detail: "Not found." }, { status: 404, headers });
  const [tenant, project, deal] = [params.tenant_id, params.project_id, params.deal_id].map(id => id.toLowerCase());
  const spec = kinds[kind];
  return writePrivate(request, [tenant, project, deal], `/apix/crm/tenants/${tenant}/projects/${project}/sales/deals/${deal}/${spec.path(change)}`,
    "Sales", spec.fields, "This deal changed. Look at it again.", (result, sent) => {
      if (result?.id !== deal || result.version !== sent.expectedVersion + 1 || typeof result.name !== "string" || result.name.length > 255
          || !slug.test(result.pipeline) || !slug.test(result.stage) || !outcomes.has(result.outcome)
          || !(result.nextFollowUpOn === null || /^\d{4}-\d{2}-\d{2}$/.test(result.nextFollowUpOn))) return null;
      if (kind === "stage" ? result.stage !== sent.stage : kind === "day" && result.nextFollowUpOn !== sent.on) return null;
      return { id: deal, name: result.name, pipeline: result.pipeline, stage: result.stage, outcome: result.outcome, version: result.version,
        nextFollowUpOn: result.nextFollowUpOn };
    }, { signedStages: true, maxBytes: 20480, method: spec.method ?? "POST", invalid: "This move is not possible." });
}
