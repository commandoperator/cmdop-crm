import assert from 'node:assert/strict';
import test from 'node:test';
import { createApiProxyRoute, reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';
import { deploymentProfiles } from '@reforms-crm/deployment-profiles';
import { createConsumerReadBoundary, isConsumerReadPath } from '../../app/_lib/gateway/consumer-read-boundary.mjs';
import { createScopedReadBoundary } from '../../app/_lib/gateway/scoped-json-read.mjs';
import { isDeploymentProfile } from '../../app/_lib/deployment-profile.mjs';

// A made-up business "office" with one list and one card under its own Django prefix.
const tenant = '11111111-1111-4111-8111-111111111111';
const project = '22222222-2222-4222-8222-222222222222';
const card = '44444444-4444-4444-8444-444444444444';
const root = `https://crm.example.test/api/apix/crm/tenants/${tenant}/projects/${project}/ext/office/`;
const uuidRule = { type: 'string', format: 'uuid' };
const base = '/apix/crm/tenants/{tenant_id}/projects/{project_id}/ext/office/';
const operation = (operationId, tail, extra = []) => ({
  operationId, method: 'GET', path: base + tail, query: {},
  pathParameters: Object.fromEntries(['tenant_id', 'project_id', ...extra].map(name => [name, uuidRule])),
});
const reads = (changes = {}) => ({
  operations: [operation('office_list', 'rooms/'), operation('office_card', 'rooms/{card_id}/', ['card_id'])],
  approvedSha256: 'unused-by-the-boundary', maxBytes: { office_list: 1024, office_card: 512 },
  project: (id, body, asked) => {
    if (id === 'office_list') return Array.isArray(body.rows) ? { rows: body.rows.length } : null;
    return body.id === asked.card_id ? { id: body.id } : null;
  },
  ...changes,
});
const answer = (value, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'content-type': 'application/json' } });
const ask = (url, { auth = 'Bearer fake.jwt.signature', method = 'GET' } = {}) =>
  new Request(url, { method, headers: auth ? { Authorization: auth } : {} });
const boundary = (GET, changes, options = {}) =>
  createConsumerReadBoundary({ GET }, { profile: 'office', tenantId: tenant, reads: reads(changes), ...options });
const never = async () => assert.fail('must not reach Django');

test('only what the profile rebuilt leaves, with private headers', async () => {
  const seen = [];
  const host = boundary(async request => { seen.push(new URL(request.url).pathname); return answer({ rows: [1, 2], id: card, secret: 'x' }); });
  const list = await host.GET(ask(root + 'rooms'));
  assert.equal(list.status, 200);
  assert.equal(list.headers.get('cache-control'), 'private, no-store');
  assert.deepEqual(await list.json(), { rows: 2 });
  assert.deepEqual(await (await host.GET(ask(root + `rooms/${card}/`))).json(), { id: card });
  assert.deepEqual(seen, [new URL(root).pathname + 'rooms/', new URL(root).pathname + `rooms/${card}/`]);
});

test('another path, tenant, profile, query or method never reaches Django', async () => {
  const host = boundary(never);
  for (const url of [root, root + 'other/', root + 'rooms/not-a-uuid/', root + `rooms/${card}/more/`, root + 'rooms/?x=1',
    root + 'rooms//', root + `rooms/${card.replace('4444-4', 'AAAA-4')}/`, root.replace(tenant, card) + 'rooms/',
    root.replace('/ext/office/', '/ext/realty/') + 'rooms/', root.replace(project, 'x') + 'rooms/'])
    assert.equal((await host.GET(ask(url))).status, 404, url);
  assert.equal((await host.GET(ask(root + 'rooms/', { method: 'POST' }))).status, 404);
  assert.equal((await host.GET(ask(root + 'rooms/', { auth: null }))).status, 401);
});

test('refusals are generic and a surprising answer is unavailable whole', async () => {
  for (const [status, want] of [[401, 401], [403, 403], [406, 406], [404, 503], [500, 503], [302, 503]]) {
    const reply = await boundary(async () => answer({ detail: 'raw upstream' }, status)).GET(ask(root + 'rooms/'));
    assert.equal(reply.status, want);
    assert.ok(!(await reply.text()).includes('raw upstream'));
  }
  const bad = [
    boundary(async () => { throw new Error('down'); }),
    boundary(async () => answer({ rows: 'no' })),
    boundary(async () => answer(null)),
    boundary(async () => answer({ rows: ['x'.repeat(2000)] })),
    boundary(async () => new Response('<p>no</p>', { headers: { 'content-type': 'text/html' } })),
    boundary(async () => answer({ rows: [] }), { project: () => { throw new Error('bug'); } }),
    boundary(async () => answer({ rows: [] }), { project: () => 'text' }),
    boundary(async () => new Response(new ReadableStream({ start() {} }), { headers: { 'content-type': 'application/json' } }), {}, { timeoutMs: 20 }),
  ];
  for (const host of bad) assert.equal((await host.GET(ask(root + 'rooms/'))).status, 503);
  const other = boundary(async () => answer({ id: tenant }));
  assert.equal((await other.GET(ask(root + `rooms/${card}/`))).status, 503);
});

test('a declaration outside its own prefix or bounds is refused whole', () => {
  const one = (change, maxBytes = { office_list: 1024 }) => () =>
    boundary(never, { operations: [{ ...operation('office_list', 'rooms/'), ...change }], maxBytes });
  assert.doesNotThrow(one({}));
  const sales = '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/';
  for (const change of [{ method: 'POST' }, { path: sales }, { path: base }, { path: base + '../sales/leads/' },
    { path: base + 'rooms' }, { path: base + 'Rooms/' }, { path: base + 'a/b/c/d/e/' }, { path: base.replace('office', 'realty') + 'rooms/' },
    { query: { q: { required: false, schema: { type: 'string' } } } }, { query: undefined }, { path: base + '{card_id}/' },
    { pathParameters: { tenant_id: uuidRule } }, { pathParameters: { tenant_id: uuidRule, project_id: { type: 'string' } } }])
    assert.throws(one(change), TypeError, JSON.stringify(change));
  for (const maxBytes of [{}, { office_list: 100 }, { office_list: 131073 }, { office_list: '1024' }])
    assert.throws(one({}, maxBytes), TypeError);
  const list = operation('office_list', 'rooms/');
  for (const changes of [{ operations: [] }, { operations: [list, list] }, { project: null },
    { operations: [operation('a', '{x_id}/', ['x_id']), operation('b', '{y_id}/', ['y_id'])], maxBytes: { a: 512, b: 512 } }])
    assert.throws(() => boundary(never, changes), TypeError);
  assert.throws(() => boundary(never, {}, { timeoutMs: 6000 }), TypeError);
  assert.throws(() => boundary(never, {}, { profile: '../x' }), TypeError);
  assert.throws(() => createConsumerReadBoundary({ GET: never }, { profile: 'office', tenantId: tenant }), TypeError);
});

test('the strict proxy serves the list only under its reviewed digest', async t => {
  const declared = reads();
  const calls = [];
  t.mock.method(globalThis, 'fetch', async url => { calls.push(String(url)); return answer({ rows: [1] }); });
  const proxy = approvedSha256 => createApiProxyRoute({
    internalOrigin: 'http://django:8000', publicOrigin: 'https://crm.example.test',
    reviewed: { operations: declared.operations, approvedSha256 }, maxBody: 0, timeoutMs: 1000,
    visitorHeader: { secret: 'x'.repeat(32), resolve: () => null },
  });
  assert.throws(() => proxy('0'.repeat(64)));
  const host = createConsumerReadBoundary(proxy(reviewedOperationDigest(declared.operations)), { profile: 'office', tenantId: tenant, reads: declared });
  assert.deepEqual(await (await host.GET(ask(root + 'rooms/'))).json(), { rows: 1 });
  assert.deepEqual(calls, [`http://django:8000/apix/crm/tenants/${tenant}/projects/${project}/ext/office/rooms/`]);
});

test('Core ships no such reads, so its own route answers 404 for every one', async () => {
  for (const profile of Object.values(deploymentProfiles)) assert.equal(profile.reads, undefined);
  assert.ok(isConsumerReadPath(new URL(root).pathname) && !isConsumerReadPath(new URL(root).pathname.replace('/ext/', '/sales/')));
  const saved = { ...process.env };
  try {
    Object.assign(process.env, { CRM_WEB_STAGE: 'integration', CRM_WEB_PROFILE: 'realty', CRM_WEB_TENANT_ID: tenant, CRM_WEB_SALES_HOST: 'enabled',
      CRM_WEB_PUBLIC_ORIGIN: 'https://crm.example.test', CRM_WEB_PROXY_VISITOR_SECRET: 'x'.repeat(32) });
    const { GET } = await import('../../app/api/apix/crm/[...path]/route.ts');
    assert.equal((await GET(ask(root.replace('office', 'realty') + 'deal-room/'))).status, 404);
  } finally {
    for (const key of Object.keys(process.env)) if (!(key in saved)) delete process.env[key];
    Object.assign(process.env, saved);
  }
});

test('the other boundaries accept a profile the deployment ships and no other name', () => {
  assert.ok(isDeploymentProfile('saas') && isDeploymentProfile('realty'));
  for (const id of ['office', '', undefined, 'toString', '__proto__']) assert.equal(isDeploymentProfile(id), false);
  assert.throws(() => createScopedReadBoundary({ GET: never }, { profile: 'office', tenantId: tenant }), TypeError);
});
