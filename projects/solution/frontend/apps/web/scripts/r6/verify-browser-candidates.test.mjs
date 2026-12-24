import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { verifyBrowserReadCandidates, auditFiles } from "./verify-browser-candidates.mjs";

const clone = (x) => structuredClone(x);
const source = JSON.parse(readFileSync(new URL("../../app/_lib/api/generated/openapi.json", import.meta.url), "utf8"));
const proposal = JSON.parse(readFileSync(new URL("./browser-read-proposal.json", import.meta.url), "utf8"));
const accessPath = proposal.operations[0].path;
const getAccess = (s) => s.paths[accessPath].get;
const reject = (s, p, message) => assert.throws(() => verifyBrowserReadCandidates(s, p), message);

test("two named GETs, no browser grants and an actual schema hash", () => {
  const result = auditFiles();
  assert.equal(result.candidate.length, 2);
  assert.deepEqual(result.candidate.map(v => v.operationId), ["crm_directory_access", "crm_workspace_inbox_access"]);
  assert.ok(result.candidate.every(v => v.method === "GET" && Object.keys(v.query).length === 0));
  assert.match(result.specSha256, /^[a-f0-9]{64}$/);
  assert.equal(result.status, "CANDIDATE_ONLY_NOT_APPROVED");
});

test("new operation, command or undeclared field fails rather than widening access", () => {
  const p = clone(proposal);
  p.operations.push({ operationId: "crm_assistant_ask", method: "POST",
    path: "/apix/crm/tenants/{tenant_id}/projects/{project_id}/assistant/threads/", responseSchema: "Unknown" });
  reject(source, p, /operation-set change/);
  const q = clone(proposal); q.operations[0].allowed = true;
  reject(source, q, /unknown candidate field/);
});

test("candidate state cannot become a runtime approval", () => {
  const p = clone(proposal); p.status = "APPROVED";
  reject(source, p, /runtime approval/);
});

test("method, path or response drift fail closed", () => {
  const s = clone(source); s.paths[accessPath].post = s.paths[accessPath].get; delete s.paths[accessPath].get;
  reject(s, proposal, /method drift/);
  const p = clone(proposal); p.operations[0].path += "extra/";
  reject(source, p, /path changed/);
  const q = clone(source); q.paths[accessPath].get.responses["200"].content["application/json"].schema.$ref = "#/components/schemas/Contact";
  reject(q, proposal, /response schema changed/);
});

test("free-text, query, missing UUID constraint or optional UUID are not silently compiled", () => {
  const s = clone(source); getAccess(s).parameters.push({ name: "ids", in: "query", schema: { type: "string" } });
  reject(s, proposal, /only two typed UUID/);
  const q = clone(source); getAccess(q).parameters[0].schema = { type: "string" };
  reject(q, proposal, /parameter schema expanded/);
  const x = clone(source); getAccess(x).parameters[0].required = false;
  reject(x, proposal, /must be required/);
});

test("unreviewed x-cfg-browser tag is a hard error", () => {
  const s = clone(source); s.paths[accessPath].get["x-cfg-browser"] = true;
  reject(s, proposal, /automatic browser grant/);
});

test("independent wire contract and prefix decision must not drift invisibly", () => {
  const s = clone(source); s.info["x-cfg-contract"] = "next-contract";
  reject(s, proposal, /API contract changed/);
  const p = clone(proposal); p.browserPrefixDecision = "/apix is accepted by proxy";
  reject(source, p, /prefix was silently assumed solved/);
});
