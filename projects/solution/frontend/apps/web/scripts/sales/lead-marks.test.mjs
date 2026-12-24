/** The production mark on a lead: one path, one method, three words, both switches (Deploy.lead_marks). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';
import { GET, POST, PUT } from '../../app/api/apix/crm/[...path]/route.ts';
import { approvedLeadMarkSha256, leadMarkOperations } from '../../app/_lib/gateway/lead-mark-reviewed-operation.mjs';

const tenant = '11111111-1111-4111-8111-111111111111', project = '22222222-2222-4222-8222-222222222222';
const lead = '33333333-3333-4333-8333-333333333333', origin = 'https://crm.example.test';
const sales = `/api/apix/crm/tenants/${tenant}/projects/${project}/sales/`;
const on = { CRM_WEB_PROFILE: 'saas', CRM_WEB_TENANT_ID: tenant, CRM_WEB_PUBLIC_ORIGIN: origin, CRM_WEB_STAGE: 'production',
  CRM_WEB_PROXY_VISITOR_SECRET: 'fixture-only-token-never-use-production-0123456789',
  CRM_WEB_SALES_HOST: 'enabled', CRM_WEB_LEAD_MARKS: 'enabled' };
const body = { commandId: '66666666-6666-4666-8666-666666666666', expectedVersion: 7, status: 'contacted' };

function setup(t, change = {}) {
  const env = { ...on, ...change }, before = Object.fromEntries(Object.keys(env).map(key => [key, process.env[key]]));
  for (const [key, value] of Object.entries(env)) if (value === undefined) delete process.env[key]; else process.env[key] = value;
  t.after(() => { for (const [key, value] of Object.entries(before)) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json({ id: lead, status: 'contacted', version: 8, dealId: null }));
}
const ask = (tail = `leads/${lead}/status/`, change = {}, headers = {}, method = 'POST') => new Request(origin + sales + tail, {
  method, body: JSON.stringify({ ...body, ...change }), headers: { Origin: origin, Authorization: 'Bearer synthetic.jwt.token',
    'Content-Type': 'application/json', Accept: 'application/json', ...headers } });

test('the operation is the reviewed one', () => {
  assert.equal(leadMarkOperations.length, 1);
  assert.equal(reviewedOperationDigest(leadMarkOperations), approvedLeadMarkSha256);
});

test('a mark reaches the deployment\'s own Django once', async t => {
  const fetcher = setup(t);
  const reply = await POST(ask());
  assert.equal(reply.status, 200, await reply.clone().text());
  assert.deepEqual(await reply.json(), { id: lead, status: 'contacted', version: 8, dealId: null });
  assert.equal(fetcher.mock.callCount(), 1);
  assert.match(String(fetcher.mock.calls[0].arguments[0]), new RegExp(`/apix/crm/tenants/${tenant}/projects/${project}/sales/leads/${lead}/status/$`));
});

test('a mark can be taken back to new', async t => {
  setup(t).mock.mockImplementation(async () => Response.json({ id: lead, status: 'new', version: 9, dealId: null }));
  const reply = await POST(ask(undefined, { status: 'new', expectedVersion: 8 }));
  assert.deepEqual([reply.status, (await reply.json()).status], [200, 'new']);
});

test('nothing else is sent', async t => {
  const fetcher = setup(t);
  for (const status of ['qualified', 'converted', 'other']) assert.equal((await POST(ask(undefined, { status }))).status, 400, status);
  assert.equal((await POST(ask(undefined, { extra: 1 }))).status, 400);
  assert.equal((await POST(ask(undefined, {}, { Origin: 'https://other.example.test' }))).status, 403);
  assert.equal((await POST(ask(undefined, {}, { Authorization: '' }))).status, 401);
  assert.equal((await POST(ask(`leads/${lead}/convert/`))).status, 404);
  assert.equal((await POST(ask(`deals/${lead}/stage/`))).status, 404);
  assert.equal((await PUT(ask(undefined, {}, {}, 'PUT'))).status, 404);
  assert.equal(fetcher.mock.callCount(), 0);
});

for (const [name, change] of Object.entries({ 'no switch': { CRM_WEB_LEAD_MARKS: undefined }, 'another word': { CRM_WEB_LEAD_MARKS: 'true' },
  'no Sales': { CRM_WEB_SALES_HOST: undefined }, 'another stage': { CRM_WEB_STAGE: 'rc' } })) {
  test(`off: ${name}`, async t => {
    const fetcher = setup(t, change);
    assert.equal((await POST(ask())).status, 404);
    assert.equal(fetcher.mock.callCount(), 0);
  });
}

const other = '99999999-9999-4999-8999-999999999999';
const inOther = tail => `${origin}/api/apix/crm/tenants/${other}/projects/${project}/sales/${tail}`;
const read = url => new Request(url, { headers: { Authorization: 'Bearer synthetic.jwt.token', Accept: 'application/json' } });
const mark = url => new Request(url, { method: 'POST', body: JSON.stringify(body), headers: { Origin: origin, Accept: 'application/json',
  Authorization: 'Bearer synthetic.jwt.token', 'Content-Type': 'application/json' } });

test('a deployment for one organization refuses another one', async t => {
  const fetcher = setup(t);
  assert.equal((await GET(read(inOther('leads/')))).status, 404);
  assert.equal((await POST(mark(inOther(`leads/${lead}/status/`)))).status, 404);
  assert.equal(fetcher.mock.callCount(), 0);
});

test('a deployment for several sends the path\'s organization to Django, which decides', async t => {
  const fetcher = setup(t, { CRM_WEB_TENANT_ID: undefined });
  assert.equal((await POST(mark(inOther(`leads/${lead}/status/`)))).status, 200);
  assert.match(String(fetcher.mock.calls[0].arguments[0]), new RegExp(`/apix/crm/tenants/${other}/projects/${project}/sales/leads/${lead}/status/$`));
  fetcher.mock.mockImplementation(async () => Response.json({ leads: [], nextCursor: null }));
  const listed = await GET(read(inOther('leads/')));
  assert.deepEqual([listed.status, await listed.json()], [200, { leads: [], nextCursor: null }]);
  fetcher.mock.mockImplementation(async () => Response.json({ detail: 'private' }, { status: 403 }));
  const refused = await GET(read(inOther('leads/')));
  assert.equal(refused.status, 403);
  assert.doesNotMatch(await refused.text(), /private/);
});

test('without a pin nothing opens before the deployed stages', async t => {
  const fetcher = setup(t, { CRM_WEB_TENANT_ID: undefined, CRM_WEB_STAGE: 'integration' });
  assert.equal((await GET(read(inOther('leads/')))).status, 404);
  assert.equal(fetcher.mock.callCount(), 0);
});
