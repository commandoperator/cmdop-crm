/**
 * First actual Next route's source-level contract, not a deployed ingress.
 * Uses the pinned framework reviewed digest, synthetic JWT strings and a
 * mocked Django fetch. Native JWT/project revocation runs in desk-web replay.
 */
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import test from 'node:test';
import { GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE } from '../../app/api/apix/crm/[...path]/route.ts';

const tenant = '11111111-1111-4111-8111-111111111111';
const project = '22222222-2222-4222-8222-222222222222';
const other = '33333333-3333-4333-8333-333333333333';
const origin = 'https://crm.example.test';
const path = `/api/apix/crm/tenants/${tenant}/projects/${project}/`;
const directory = path + 'directory-access/';
const inbox = path + 'workspace/inbox/';
const obligations = path + 'workspace/obligations/';
const grant = { read: true, create: false, identityChange: false, relationChange: false };
const receipt = { tenantId: tenant, projectId: project, viewId: 'inbox', viewerId: '7', accessRevision: 'a'.repeat(64) };
const owed = { today:'2026-12-10', sources:[
  {id:'mail',kinds:['reply','waiting'],coverage:'incomplete',truncated:false},
  {id:'deals',kinds:['followup'],coverage:'unavailable',truncated:false},
  {id:'tasks',kinds:['promised','waiting'],coverage:'unavailable',truncated:false},
], items:[{id:'mail:44444444-4444-4444-8444-444444444444',kind:'reply',sourceId:'mail',
  contactId:null,contactName:'Sam',dealId:null,dealName:null,dueOn:'2026-12-09',revision:'1'}] };
const headers = { Authorization: 'Bearer synthetic.jwt.signature' };

function scopedEnv(t) {
  const names = ['CRM_WEB_PROFILE', 'CRM_WEB_TENANT_ID', 'CRM_WEB_PUBLIC_ORIGIN', 'CRM_WEB_PROXY_VISITOR_SECRET'];
  const previous = Object.fromEntries(names.map(name => [name, process.env[name]]));
  Object.assign(process.env, { CRM_WEB_PROFILE: 'saas', CRM_WEB_TENANT_ID: tenant,
    CRM_WEB_PUBLIC_ORIGIN: origin, CRM_WEB_PROXY_VISITOR_SECRET: 'synthetic-only-proxy-signing-secret-non-production-123' });
  t.after(() => { for (const name of names) {
    if (previous[name] === undefined) delete process.env[name];
    else process.env[name] = previous[name];
  } });
}
const request = (url = directory, requestHeaders = headers, method = 'GET') =>
  new Request(origin + url, { method, headers: requestHeaders });

async function expect(response, status, data) {
  assert.equal(response.status, status, await response.clone().text());
  assert.equal(response.headers.get('cache-control'), 'private, no-store');
  assert.equal(response.headers.get('set-cookie'), null);
  assert.deepEqual(await response.json(), data);
}

test('the original three GETs survive the Next 16 trailing-slash normalization', async t => {
  scopedEnv(t);
  let last = '';
  const fetch = t.mock.method(globalThis, 'fetch', async url => {
    last = String(url);
    const output = last.includes('/workspace/obligations/') ? owed : last.includes('/workspace/inbox/') ? receipt : grant;
    return Response.json({ ...output, privateNote: 'withheld' });
  });
  for (const [path, data] of [[directory, grant], [inbox, receipt], [obligations, owed]]) {
    for (const presented of [path, path.slice(0, -1)]) {
      await expect(await GET(request(presented)), 200, data);
      assert.equal(last, 'http://django:8000' + path.slice(4));
    }
  }
  assert.equal(fetch.mock.callCount(), 6);
});

test('both legacy Next route modules are physically absent in this source tree', () => {
  const root = new URL('../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/', import.meta.url);
  for (const route of ['workspace/inbox/route.ts', 'directory-access/route.ts']) {
    assert.equal(existsSync(new URL(route, root)), false, route);
  }
});

test('missing deployment origin or signing secret blocks all private operations', async t => {
  scopedEnv(t);
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json(grant));
  for (const name of ['CRM_WEB_PUBLIC_ORIGIN', 'CRM_WEB_PROXY_VISITOR_SECRET', 'CRM_WEB_TENANT_ID']) {
    const old = process.env[name];
    delete process.env[name];
    await expect(await GET(request(directory)), 404, { detail: 'Not found.' });
    await expect(await GET(request(obligations)), 404, { detail:'Not found.' });
    process.env[name] = old;
  }
  assert.equal(fetch.mock.callCount(), 0);
});

test('guest, unknown route, foreign tenant, query and unsafe methods cannot read Django', async t => {
  scopedEnv(t);
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json(grant));
  await expect(await GET(request(directory, {})), 401, { detail: 'Authentication required.' });
  for (const invalid of [directory.replace(tenant, other), obligations.replace(tenant, other), path + 'sales/assistant/',
    directory + '?ids=', directory + '?foo=1', inbox + '?page=1', obligations + '?ids=', obligations + '?after=3',
    directory.replace(project, 'bad-id')]) {
    await expect(await GET(request(invalid)), 404, { detail: 'Not found.' });
  }
  for (const handler of [HEAD, OPTIONS, POST, PUT, PATCH, DELETE]) {
    await expect(await handler(), 404, { detail: 'Not found.' });
  }
  assert.equal(fetch.mock.callCount(), 0);
});

test('JWT/project grants remain Django authority and errors are neutral', async t => {
  scopedEnv(t);
  let status = 403;
  t.mock.method(globalThis, 'fetch', async () => Response.json({ backendSecret: 'not forwarded' }, { status }));
  await expect(await GET(request(directory)), 403, { detail: 'Directory unavailable.' });
  status = 401;
  await expect(await GET(request(inbox)), 401, { detail: 'Authentication required.' });
  status = 406;
  await expect(await GET(request(inbox)), 406, { detail: 'JSON response required.' });
  status = 503;
  await expect(await GET(request(inbox)), 503, { detail: 'Workspace service unavailable.' });
  await expect(await GET(request(obligations)), 503, { detail: 'Obligations unavailable.' });
});
