/**
 * A synthetic proof with the *installed, pinned* framework proxy compiler.
 * This is NOT a browser approval: test-only digest derives from the fixture.
 * Production must use an independently pinned owner-reviewed digest and meet
 * tenant/session and response-projection gates before registering a route.
 */
import assert from "node:assert/strict";
import test from "node:test";
import {
  compileReviewedBrowserPolicy,
  reviewedOperationDigest,
} from "@djangocfg/nextjs/api-proxy";
import { auditFiles } from "./verify-browser-candidates.mjs";

const a = "11111111-1111-4111-8111-111111111111";
const b = "22222222-2222-4222-8222-222222222222";
const base = `/api/apix/crm/tenants/${a}/projects/${b}/`;
const access = `${base}directory-access/`;
const inbox = `${base}workspace/inbox/`;

const candidates = auditFiles().candidate;
const testOnlyDigest = reviewedOperationDigest(candidates);
const policy = compileReviewedBrowserPolicy(candidates, testOnlyDigest);

test("exact two GET operations are admitted by pinned public policy compiler", () => {
  assert.equal(candidates.length, 2);
  assert.deepEqual(policy.admit("GET", access), {
    operationId: "crm_directory_access",
    upstreamPath: access.slice(4),
    search: "",
  });
  assert.deepEqual(policy.admit("GET", inbox), {
    operationId: "crm_workspace_inbox_access",
    upstreamPath: inbox.slice(4),
    search: "",
  });
});

test("public compiler requires /api/ and never accepts legacy /apix directly", () => {
  assert.equal(policy.admit("GET", access.replace(/^\/api/, "")), null);
  assert.equal(policy.admit("GET", access.replace(/^\/api\/apix/, "/api")), null);
  assert.equal(policy.admit("GET", "/api/"), null);
});

test("no writes, HEAD, OPTIONS or unlisted operation may reach the source", () => {
  for (const method of ["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]) {
    assert.equal(policy.admit(method, access), null);
  }
  assert.equal(policy.admit("GET", `${base}workspace/obligations/`), null);
  assert.equal(policy.admit("POST", `${base}assistant/threads/`), null);
});

test("unknown and repeated query parameters refuse before backend fetch", () => {
  for (const suffix of ["?ids=", "?after=3", "?ids=a&ids=b", "?x=1&x=2", "?x", "#hash"]) {
    assert.equal(policy.admit("GET", access + suffix), null, suffix);
  }
});

test("strict UUID spelling, path and encoded traversal are required", () => {
  for (const value of ["not-a-uuid", "../../tmp", "%2e%2e", "", "11111111-1111-1111-1111-zzzzzzzzzzzz"]) {
    assert.equal(policy.admit("GET", access.replace(a, value)), null, value);
  }
  assert.equal(policy.admit("GET", access.replace("directory-access/", "directory-access")), null);
  assert.equal(policy.admit("GET", access.replace("directory-access", "directory")), null);
});

test("approval cannot be inferred from the current live candidate", () => {
  assert.match(testOnlyDigest, /^[a-f0-9]{64}$/);
  assert.throws(() => compileReviewedBrowserPolicy(candidates, "0".repeat(64)), /digest|approved|manifest/i);
  const modified = structuredClone(candidates);
  modified[0].path = modified[0].path.replace("directory-access", "directory");
  assert.throws(() => compileReviewedBrowserPolicy(modified, testOnlyDigest), /digest|approved|manifest/i);
});
