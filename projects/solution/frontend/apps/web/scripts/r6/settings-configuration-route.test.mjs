/** The Settings configuration read through its real route. Invented rows only. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { GET } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/sales/schema/route.ts';

const tenantId = '11111111-1111-4111-8111-111111111111';
const projectId = '22222222-2222-4222-8222-222222222222';
const path = `/apix/crm/tenants/${tenantId}/projects/${projectId}/sales/schema/`;
const body = { tenantId, projectId, viewerId: '17', schema: {
  pipelines: [{ key: 'new', name: 'New business', stages: [{ key: 'open', name: 'Open', outcome: 'open', weight: 20, ownerOnly: false, archived: false, deals: 3 }] }],
  choices: [], brands: [], changes: [],
  sources: [{ key: 'website', name: 'Website', brand: null, sender: 'arrived', replies: 'none', enabled: true, autopilot: false, pipelineKey: '', excludedMarkets: [] }],
} };

async function read(t, answer, { sales = 'enabled', headers = { Authorization: 'Bearer fixture' }, query = '' } = {}) {
  process.env.CRM_WEB_STAGE = 'production';
  delete process.env.CRM_WEB_TENANT_ID;
  if (sales) process.env.CRM_WEB_SALES_HOST = sales; else delete process.env.CRM_WEB_SALES_HOST;
  const fetch = t.mock.method(globalThis, 'fetch', async () => answer);
  const result = await GET(new Request('https://crm.example.test' + path + query, { headers }), { params: Promise.resolve({ tenant_id: tenantId, project_id: projectId }) });
  const calls = fetch.mock.calls.map(call => new URL(call.arguments[0]).pathname);
  fetch.mock.restore();
  assert.match(result.headers.get('cache-control'), /no-store/);
  return { status: result.status, text: await result.text(), calls };
}

test('known fields of this project pass and nothing else', async t => {
  const extra = structuredClone(body);
  Object.assign(extra.schema.sources[0], { bcc: 'hidden@example.test', replyStandard: 'hidden words' });
  const done = await read(t, Response.json({ ...extra, members: ['hidden'] }));
  assert.equal(done.status, 200);
  assert.deepEqual(JSON.parse(done.text), body);
  assert.deepEqual(done.calls, [path]);
});

test('another project, a malformed answer and a refusal show no row', async t => {
  for (const wrong of [{ ...body, projectId: tenantId }, { ...body, tenantId: projectId }, { ...body, viewerId: '' }, { ...body, schema: { ...body.schema, sources: null } }, null]) {
    const done = await read(t, Response.json(wrong));
    assert.equal(done.status, 503);
    assert.doesNotMatch(done.text, /Website/);
  }
  assert.equal((await read(t, Response.json({ detail: 'Website' }, { status: 403 }))).status, 403);
  assert.equal((await read(t, Response.json(body, { status: 500 }))).status, 503);
});

test('without Sales, a sign-in or with a query nothing reaches Django', async t => {
  for (const [options, status] of [[{ sales: '' }, 404], [{ sales: 'yes' }, 404], [{ headers: {} }, 401], [{ query: '?history_limit=1' }, 400]]) {
    const done = await read(t, Response.json(body), options);
    assert.deepEqual([done.status, done.calls], [status, []]);
  }
});
