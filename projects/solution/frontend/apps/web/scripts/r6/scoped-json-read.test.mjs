import assert from "node:assert/strict";
import test from "node:test";
import { createApiProxyRoute, reviewedOperationDigest } from "@djangocfg/nextjs/api-proxy";
import { auditFiles } from "./verify-browser-candidates.mjs";
import { createScopedReadBoundary, projectScopedJson } from "../../app/_lib/gateway/scoped-json-read.mjs";

const TENANT = "11111111-1111-4111-8111-111111111111";
const PROJECT = "22222222-2222-4222-8222-222222222222";
const OTHER = "33333333-3333-4333-8333-333333333333";
const ORIGIN = "https://crm.example.test";
const PREFIX = `/api/apix/crm/tenants/${TENANT}/projects/${PROJECT}`;
const directory = `${PREFIX}/directory-access/`;
const inbox = `${PREFIX}/workspace/inbox/`;
const receipt = () => ({ tenantId: TENANT, projectId: PROJECT, viewId: "inbox", viewerId: "7",
  accessRevision: "a".repeat(64) });
const permit = () => ({ read: true, create: false, identityChange: false, relationChange: true });
const request = (path = directory, headers = { Authorization: "Bearer header.payload.signature" }, method = "GET") =>
  new Request(ORIGIN + path, { method, headers });
const json = (payload, status = 200, headers = {}) => new Response(JSON.stringify(payload), {
  status, headers: { "content-type": "application/json", ...headers },
});

// Only test fixtures compute this digest. No production approval or new Next route is created.
const candidates = auditFiles().candidate;
const pinnedForTest = reviewedOperationDigest(candidates);
function boundary(options = {}) {
  const downstream = createApiProxyRoute({
    internalOrigin: "http://django-internal:8000",
    publicOrigin: ORIGIN,
    reviewed: { operations: candidates, approvedSha256: pinnedForTest },
    visitorHeader: { secret: "strictly-a-synthetic-test-signing-secret-123", resolve: () => null },
  });
  return createScopedReadBoundary(downstream, { profile: "realty", tenantId: TENANT, ...options });
}

async function body(result, status = 200) {
  assert.equal(result.status, status, await result.clone().text());
  assert.equal(result.headers.get("cache-control"), "private, no-store");
  assert.equal(result.headers.get("vary"), "Authorization, Accept");
  assert.equal(result.headers.get("set-cookie"), null);
  assert.equal(result.headers.get("x-debug"), null);
  return result.json();
}

test("raw backend field injection is reduced to exact directory projection", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async () => json({
    ...permit(), secret: "must not leak", rawToken: "must not leak", accessRevision: "not requested",
  }, 200, { "set-cookie": "jwt=private", "x-debug": "secret", "cache-control": "public, max-age=600" }));
  assert.deepEqual(await body(await boundary().GET(request())), permit());
  assert.equal(upstream.mock.callCount(), 1);
  const [url, init] = upstream.mock.calls[0].arguments;
  assert.equal(String(url), `http://django-internal:8000${directory.slice(4)}`);
  const forwarded = new Headers(init.headers);
  assert.equal(forwarded.get("authorization"), "Bearer header.payload.signature");
  assert.equal(forwarded.has("cookie"), false);
  assert.equal(forwarded.has("x-forwarded-for"), false);
  assert.equal(forwarded.has("x-client-key"), false);
});

test("workspace receipt preserves actual project and revision, drops extra metadata", async t => {
  t.mock.method(globalThis, "fetch", async () => json({ ...receipt(), internalNotes: ["private"],
    roleDetails: { privileged: true } }));
  assert.deepEqual(await body(await boundary().GET(request(inbox))), receipt());
});

test("invalid env profile and tenant fail before any handler is exposed", () => {
  for (const extra of [{ profile: "unknown" }, { tenantId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa".toUpperCase() }, { tenantId: "bad" }]) {
    assert.throws(() => boundary(extra), /configured profile and canonical tenant/);
  }
  for (const extra of [{ maxResponseBytes: 99999 }, { maxResponseBytes: 0 }, { responseTimeoutMs: 0 },
    { responseTimeoutMs: 6000 }]) assert.throws(() => boundary(extra), /Response bounds/);
  assert.throws(() => createScopedReadBoundary(null, { profile: "realty", tenantId: TENANT }), /Strict proxy/);
});

test("foreign tenant and invalid paths fail before any fetch or data read", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async () => json(permit()));
  const gate = boundary();
  for (const path of [directory.replace(TENANT, OTHER), directory.replace(PROJECT, "bad"),
    directory.replace("directory-access", "directory"),
    `${PREFIX}/workspace/obligations/`, directory.slice(4), directory.replace(/^\/api\/apix/, "/api"),
    directory + "?after=5", directory + "?ids=", directory + "?x=1&x=2"] ) {
    const result = await gate.GET(request(path));
    assert.equal(result.status, 404, `preflight admitted ${path}`);
    assert.deepEqual(await body(result, 404), { detail: "Not found." });
  }
  assert.equal(upstream.mock.callCount(), 0);
});

test("same-tenant sibling project is never implicitly authorized; Django decides", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async target => {
    assert.equal(String(target), `http://django-internal:8000${directory.replace(PROJECT, OTHER).slice(4)}`);
    return json({ private: "not granted" }, 403);
  });
  const response = await boundary().GET(request(directory.replace(PROJECT, OTHER)));
  assert.deepEqual(await body(response, 403), { detail: "Directory unavailable." });
  assert.equal(upstream.mock.callCount(), 1);
});

test("missing, forged-looking or invalid Bearer refuses before upstream", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async () => json(permit()));
  const gate = boundary();
  for (const headers of [{}, { Cookie: "auth=token" }, { Authorization: "Basic password" },
    { Authorization: "Bearer abc def" }, { Authorization: "Bearer token, Bearer other" }]) {
    const reply = await gate.GET(request(directory, headers));
    assert.deepEqual(await body(reply, 401), { detail: "Authentication required." });
    assert.equal(reply.headers.get("www-authenticate"), "Bearer");
  }
  assert.equal(upstream.mock.callCount(), 0);
});

test("a bearer string is not authorization: Django remains the real JWT and grant authority", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async (_url, init) => {
    const token = new Headers(init.headers).get("authorization");
    return token === "Bearer expired" ? json({ raw: "backend session" }, 401) :
      json({ raw: "not authorised", bearer: "private" }, 403);
  });
  for (const token of ["expired", "valid-looking-but-withdrawn"]) {
    const result = await boundary().GET(request(directory, { Authorization: `Bearer ${token}` }));
    assert.deepEqual(await body(result, token === "expired" ? 401 : 403), {
      detail: token === "expired" ? "Authentication required." : "Directory unavailable.",
    });
  }
  assert.equal(upstream.mock.callCount(), 2);
});

test("wrong project, unknown view, invalid revision and actor shape withhold the entire receipt", async t => {
  let current = receipt();
  t.mock.method(globalThis, "fetch", async () => json(current));
  const gate = boundary();
  for (const update of [{ tenantId: OTHER }, { projectId: OTHER }, { viewId: "draft" },
    { viewerId: "" }, { viewerId: " ".repeat(3) }, { viewerId: "x".repeat(129) },
    { accessRevision: "old" }, { accessRevision: "A".repeat(64) }, { accessRevision: null }]) {
    current = { ...receipt(), ...update };
    assert.deepEqual(await body(await gate.GET(request(inbox)), 503), {
      detail: "Workspace service unavailable.",
    });
  }
});

test("invalid directory grants never silently become a viewer permission", async t => {
  let current = permit();
  t.mock.method(globalThis, "fetch", async () => json(current));
  const gate = boundary();
  for (const update of [{ read: false }, { read: null }, { create: "true" },
    { identityChange: null }, { relationChange: 1 }]) {
    current = { ...permit(), ...update };
    assert.deepEqual(await body(await gate.GET(request()), 503), {
      detail: "Directory service unavailable.",
    });
  }
});

test("upstream errors, non-JSON, missing body, bad JSON and HTTP redirect leak nothing", async t => {
  let upstreamResponse = json(permit());
  t.mock.method(globalThis, "fetch", async () => upstreamResponse);
  const gate = boundary();
  const bad = [
    json({ raw: "unavailable" }, 406), json({ raw: "oops" }, 500),
    new Response("<script>secret</script>", { headers: { "content-type": "text/html" } }),
    new Response("not json", { headers: { "content-type": "application/json" } }),
    new Response(null, { status: 200, headers: { "content-type": "application/json" } }),
    new Response("", { headers: { "content-type": "application/json" } }),
    new Response("{}", { headers: { "content-type": "application/json", "content-length": "50000" } }),
    new Response("{}", { headers: { "content-type": "application/json", "content-length": "banana" } }),
  ];
  for (const sample of bad) {
    upstreamResponse = sample;
    const result = await gate.GET(request());
    const expectedStatus = sample.status === 406 ? 406 : 503;
    assert.ok(!(await result.clone().text()).includes("secret"));
    assert.deepEqual(await body(result, expectedStatus), {
      detail: sample.status === 406 ? "JSON response required." : "Directory service unavailable.",
    });
  }
});

test("even a chunked 200 JSON body cannot exceed the response cap", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode('{"read":true,'));
      controller.enqueue(new Uint8Array(160));
      controller.close();
    },
  }), { headers: { "content-type": "application/json" } }));
  assert.deepEqual(await body(await boundary({ maxResponseBytes: 128 }).GET(request()), 503), {
    detail: "Directory service unavailable.",
  });
});

test("a stalled 200 response body is bounded by its own deadline", async t => {
  t.mock.method(globalThis, "fetch", async () => new Response(new ReadableStream({
    start() { /* upstream never produces bytes */ },
  }), { headers: { "content-type": "application/json" } }));
  const reply = await boundary({ responseTimeoutMs: 25 }).GET(request());
  assert.deepEqual(await body(reply, 503), { detail: "Directory service unavailable." });
});

test("aborted request, upstream failure and unsupported methods fail closed", async t => {
  const upstream = t.mock.method(globalThis, "fetch", async () => { throw new Error("internal target SECRET"); });
  const gate = boundary();
  assert.deepEqual(await body(await gate.GET(request()), 503), { detail: "Directory service unavailable." });
  for (const method of ["POST", "PUT", "DELETE", "HEAD", "OPTIONS"]) {
    assert.deepEqual(await body(await gate.GET(request(directory, {}, method)), 404), { detail: "Not found." });
  }
  const controller = new AbortController();
  controller.abort();
  const req = new Request(ORIGIN + directory, { headers: { Authorization: "Bearer token" }, signal: controller.signal });
  assert.deepEqual(await body(await gate.GET(req), 503), { detail: "Directory service unavailable." });
  assert.equal(upstream.mock.callCount(), 2);
});

test("the raw projector is finite and cannot invent a grant or expose a foreign receipt", () => {
  assert.equal(projectScopedJson("directory-access", { ...permit(), read: false }, TENANT, PROJECT), null);
  assert.equal(projectScopedJson("workspace/inbox", { ...receipt(), projectId: OTHER }, TENANT, PROJECT), null);
  assert.equal(projectScopedJson("unreviewed", permit(), TENANT, PROJECT), null);
  assert.deepEqual(projectScopedJson("directory-access", { ...permit(), secret: "private" }, TENANT, PROJECT), permit());
});

test("projected GET semantics match the prior pinned Next JSON contract on synthetic responses", async t => {
  // The outcomes of the handlers this one replaced, frozen here.
  let answer = () => json(permit());
  t.mock.method(globalThis, "fetch", async () => answer());
  const cases = [
    { path: directory, source: [
      () => json({ ...permit(), privateAdminNote: "must disappear" }),
      () => json({ ...permit(), create: "yes" }),
      () => json({ read: false, create: false, identityChange: false, relationChange: false }),
      () => json({ leakedDetail: "token" }, 403),
      () => json({ leakedDetail: "token" }, 401),
      () => json({ leakedDetail: "token" }, 406),
      () => json({ leakedDetail: "token" }, 503),
    ], expected: [
      [200, permit()], [503, { detail: "Directory service unavailable." }],
      [503, { detail: "Directory service unavailable." }],
      [403, { detail: "Directory unavailable." }],
      [401, { detail: "Authentication required." }],
      [406, { detail: "JSON response required." }],
      [503, { detail: "Directory service unavailable." }],
    ] },
    { path: inbox, source: [
      () => json({ ...receipt(), extraAudit: "must disappear" }),
      () => json({ ...receipt(), projectId: OTHER }),
      () => json({ ...receipt(), accessRevision: "invalid" }),
      () => json({ raw: "no grant" }, 403),
      () => json({ raw: "invalid session" }, 401),
      () => json({ raw: "not JSON" }, 406),
      () => json({ raw: "error" }, 502),
    ], expected: [
      [200, receipt()], [503, { detail: "Workspace service unavailable." }],
      [503, { detail: "Workspace service unavailable." }],
      [403, { detail: "Workspace unavailable." }],
      [401, { detail: "Authentication required." }],
      [406, { detail: "JSON response required." }],
      [503, { detail: "Workspace service unavailable." }],
    ] },
  ];
  for (const group of cases) {
    for (let i = 0; i < group.source.length; i += 1) {
      answer = group.source[i];
      const [status, expected] = group.expected[i];
      const result = await boundary().GET(request(group.path));
      assert.equal(result.status, status, `${group.path}[${i}] status drift`);
      assert.deepEqual(await result.json(), expected, `${group.path}[${i}] payload drift`);
      assert.equal(result.headers.get("cache-control"), "private, no-store");
      assert.equal(result.headers.get("set-cookie"), null);
    }
  }
});
