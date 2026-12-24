// The reply dock saves what the person typed as the next draft revision. The
// gateway forwards exactly operationId, expectedNumber and body, bounded, and returns only the new revision.
import assert from 'node:assert/strict';
import test from 'node:test';
import { POST } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/inquiries/[source_id]/draft/revisions/route.ts';

const tenant = '11111111-1111-4111-8111-111111111111';
const project = '22222222-2222-4222-8222-222222222222';
const source = '44444444-4444-4444-8444-444444444444';
const operation = '66666666-6666-4666-8666-666666666666';
const revision = '77777777-7777-4777-8777-777777777777';
const path = `/apix/crm/tenants/${tenant}/projects/${project}/inquiries/${source}/draft/revisions/`;
const typed = 'Thank you, Tuesday at ten works.\n\n- parking at the back\n- say "body" twice: "body"';

async function withHost(reply, run) {
  const saved = { profile: process.env.CRM_WEB_PROFILE, tenant: process.env.CRM_WEB_TENANT_ID, fetch: globalThis.fetch };
  const calls = [];
  process.env.CRM_WEB_PROFILE = 'saas';
  process.env.CRM_WEB_TENANT_ID = tenant;
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method, body: init.body });
    return typeof reply === 'function' ? reply(JSON.parse(init.body)) : reply;
  };
  try { return await run(calls); } finally {
    globalThis.fetch = saved.fetch;
    for (const [key, value] of [['CRM_WEB_PROFILE', saved.profile], ['CRM_WEB_TENANT_ID', saved.tenant]]) {
      if (value === undefined) delete process.env[key]; else process.env[key] = value;
    }
  }
}

const request = (body, extra = {}) => new Request(`https://crm.example.test${path}`, {
  method: 'POST', body: typeof body === 'string' ? body : JSON.stringify(body),
  headers: { Authorization: 'Bearer t', 'Content-Type': 'application/json', 'Sec-Fetch-Site': 'same-origin', ...extra },
});
const save = (body, extra) => POST(request(body, extra), { params: Promise.resolve({ tenant_id: tenant, project_id: project, source_id: source }) });
const saved = sent => Response.json({ sourceId: source, draft: { revisionId: revision, number: sent.expectedNumber + 1, body: 'dropped' }, extra: 1 });

test('the typed reply goes to Django as exactly three fields and only the new revision comes back', () =>
  withHost(saved, async calls => {
    const response = await save({ operationId: operation, expectedNumber: 0, body: typed });
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('Cache-Control'), 'private, no-store');
    assert.deepEqual(await response.json(), { sourceId: source, draft: { revisionId: revision, number: 1 } });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].method, 'POST');
    assert.ok(calls[0].url.endsWith(path));
    assert.deepEqual(JSON.parse(calls[0].body), { operationId: operation, expectedNumber: 0, body: typed });
    const long = await save({ operationId: operation, expectedNumber: 3, body: '\u{1F600}'.repeat(4000) });
    assert.equal(long.status, 200);
  }));

test('a body that is not exactly the three bounded fields never reaches Django', () =>
  withHost(saved, async calls => {
    for (const body of [
      { operationId: operation, expectedNumber: 0 },
      { operationId: operation, expectedNumber: 0, body: typed, to: ['x@example.test'] },
      { operationId: operation, expectedNumber: '0', body: typed },
      { operationId: operation, expectedNumber: -1, body: typed },
      { operationId: operation, expectedNumber: 1.5, body: typed },
      { operationId: 'abcdef66-6666-4666-8666-666666666666'.toUpperCase(), expectedNumber: 0, body: typed },
      { operationId: operation, expectedNumber: 0, body: 42 },
      { operationId: operation, expectedNumber: 0, body: 'x'.repeat(4001) },
      `{"operationId":"${operation}","expectedNumber":0,"body":"a","body":"b"}`,
      'x'.repeat(1024 + 12 * 4000 + 1),
    ]) assert.equal((await save(body)).status, 400, String(JSON.stringify(body)).slice(0, 120));
    assert.equal((await save({ operationId: operation, expectedNumber: 0, body: typed }, { 'Sec-Fetch-Site': 'cross-site' })).status, 403);
    assert.equal(calls.length, 0);
  }));

test('a stale revision is a conflict, a wrong reply is unavailable, and no review host is not found', async () => {
  const ok = { operationId: operation, expectedNumber: 2, body: typed };
  await withHost(new Response('{}', { status: 409 }), async () => {
    const response = await save(ok);
    assert.equal(response.status, 409);
    assert.deepEqual(await response.json(), { detail: 'This draft changed elsewhere.' });
  });
  await withHost(new Response('{}', { status: 404 }), async () => assert.equal((await save(ok)).status, 404));
  await withHost(() => Response.json({ sourceId: source, draft: { revisionId: revision, number: 9 } }),
    async () => assert.equal((await save(ok)).status, 503));
});
