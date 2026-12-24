/**
 * OFFLINE spec-vs-product review only. It does not grant browser access.
 * This is deliberately NOT a mirror of the framework's runtime proxy compiler.
 * A candidate also needs separate tenant/actor, prefix, response-minimization
 * and exact framework digest reviews before being used by createApiProxyRoute.
 */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const here = new URL("./", import.meta.url);
const specPath = new URL("../../app/_lib/api/generated/openapi.json", here);
const proposalPath = new URL("./browser-read-proposal.json", here);
const fixedIds = ["crm_directory_access", "crm_workspace_inbox_access"];
const fixedPath = {
  crm_directory_access: "/apix/crm/tenants/{tenant_id}/projects/{project_id}/directory-access/",
  crm_workspace_inbox_access: "/apix/crm/tenants/{tenant_id}/projects/{project_id}/workspace/inbox/",
};
const fixedResponses = {
  crm_directory_access: "DirectoryAccess",
  crm_workspace_inbox_access: "WorkspaceInboxReceipt",
};
const excludedActions = [
  "crm_assistant_ask", "crm_assistant_decide", "crm_assistant_stop",
  "crm_directory_create", "crm_directory_rename", "crm_directory_channel_add",
  "crm_directory_restriction_release", "crm_sales_deal_stage", "crm_sales_deal_follow_up",
  "crm_sales_lead_attach", "crm_sales_lead_convert", "crm_sales_lead_status",
];

const isRecord = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const exactly = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const keysEqual = (value, names) => isRecord(value) && exactly(Object.keys(value).sort(), [...names].sort());

/** Pure offline qualification: no network, no frontend route registration. */
export function verifyBrowserReadCandidates(spec, proposal) {
  assert.equal(proposal?.schemaVersion, 1, "proposal schema version changed");
  assert.equal(proposal.status, "CANDIDATE_ONLY_NOT_APPROVED", "runtime approval is not part of this review");
  assert.equal(proposal.upstreamPrefix, "/apix/crm", "upstream prefix changed");
  assert.equal(proposal.browserPrefixDecision, "OPEN: framework strict handler accepts /api/ only", "prefix was silently assumed solved");
  assert.equal(Array.isArray(proposal.operations), true, "proposal operations missing");
  assert.deepEqual(proposal.operations.map(o => o.operationId), fixedIds, "operation-set change requires a new review");
  assert.equal(spec?.info?.["x-cfg-contract"], "2.3.415", "upstream API contract changed");
  assert.ok(isRecord(spec.paths), "OpenAPI paths missing");

  const operations = new Map();
  for (const [path, methods] of Object.entries(spec.paths)) {
    assert.ok(isRecord(methods), "OpenAPI path item changed");
    for (const [method, op] of Object.entries(methods)) {
      if (!isRecord(op) || !op.operationId) continue;
      assert.equal(operations.has(op.operationId), false, "duplicate OpenAPI operationId");
      operations.set(op.operationId, { path, method: method.toUpperCase(), op });
      // No automatic x-cfg-browser grant may enter this product unnoticed.
      assert.notEqual(op["x-cfg-browser"], true, "automatic browser grant requires a separate review");
    }
  }
  assert.ok(operations.size >= 30, "unexpectedly small CRM schema; review source registration");
  for (const id of excludedActions) assert.ok(operations.has(id), `missing refusal canary ${id}`);
  const result = [];
  for (const candidate of proposal.operations) {
    assert.ok(keysEqual(candidate, ["operationId", "method", "path", "responseSchema"]), "unknown candidate field");
    const id = candidate.operationId;
    assert.equal(candidate.method, "GET", "this review is read-only");
    assert.equal(candidate.path, fixedPath[id], "path changed without review");
    assert.equal(candidate.responseSchema, fixedResponses[id], "response type changed without review");
    const source = operations.get(id);
    assert.ok(source, `OpenAPI operation missing: ${id}`);
    assert.equal(source.method, "GET", "method drift (writes must not be admitted)");
    assert.equal(source.path, candidate.path, "path drift");
    assert.equal(source.op.requestBody, undefined, "unexpected GET body");
    assert.equal(source.op["x-cfg-browser"], undefined, "browser permission set upstream unexpectedly");
    const ps = source.op.parameters;
    assert.ok(Array.isArray(ps) && ps.length === 2, "only two typed UUID path parameters reviewed");
    const names = ps.map(p => p.name).sort();
    assert.deepEqual(names, ["project_id", "tenant_id"], "unexpected path/query parameter");
    for (const p of ps) {
      assert.equal(p.in, "path", "query or header parameter needs separate review");
      assert.equal(p.required, true, "UUID path parameter must be required");
      assert.ok(keysEqual(p.schema, ["type", "format"]), "parameter schema expanded");
      assert.equal(p.schema.type, "string");
      assert.equal(p.schema.format, "uuid", "UUID constraint dropped");
    }
    assert.equal(source.op.responses?.["200"]?.content?.["application/json"]?.schema?.$ref,
      `#/components/schemas/${candidate.responseSchema}`, "response schema changed");
    assert.ok(source.op.responses?.["401"] && source.op.responses?.["403"], "authentication/denial response removed");
    assert.equal(source.op.tags?.includes("crm"), true, "operation left the CRM group");
    result.push({ operationId: id, method: "GET", path: candidate.path,
      pathParameters: { project_id: { type: "string", format: "uuid" }, tenant_id: { type: "string", format: "uuid" } },
      query: {} });
  }
  assert.equal(result.length, 2);
  assert.ok(excludedActions.every(id => !result.some(v => v.operationId === id)));
  return result;
}

export function auditFiles() {
  const specText = readFileSync(specPath, "utf8");
  const spec = JSON.parse(specText);
  const proposal = JSON.parse(readFileSync(proposalPath, "utf8"));
  const candidate = verifyBrowserReadCandidates(spec, proposal);
  const specSha256 = createHash("sha256").update(specText).digest("hex");
  return { candidate, specSha256, status: proposal.status };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const audit = auditFiles();
  console.log(`Source qualified: ${audit.candidate.length} read-only CANDIDATES; spec SHA-256 ${audit.specSha256}`);
  console.log("NO BROWSER GRANT: prefix, tenant/session binding, response projection and independent approval remain open.");
}
