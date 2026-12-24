// conversation-files U0: the byte route of the gateway (shared with the calls audio).
import assert from 'node:assert/strict';
import test from 'node:test';
import { streamPrivate } from '../../app/apix/crm/_shared/private-stream.mjs';

const tenant = '11111111-1111-4111-8111-111111111111';
const project = '22222222-2222-4222-8222-222222222222';
const path = `/apix/crm/tenants/${tenant}/projects/${project}/files/x/`;

async function withEnv(env, upstream, run) {
  const keys = ['CRM_WEB_STAGE', 'CRM_WEB_PROFILE', 'CRM_WEB_TENANT_ID'];
  const saved = Object.fromEntries(keys.map(k => [k, process.env[k]]));
  const savedFetch = globalThis.fetch;
  const calls = [];
  for (const k of keys) delete process.env[k];
  Object.assign(process.env, { CRM_WEB_PROFILE: 'saas', CRM_WEB_TENANT_ID: tenant, ...env });
  globalThis.fetch = async (url, init = {}) => { calls.push({ url: String(url), init }); return upstream(init); };
  try { return await run(calls); } finally {
    globalThis.fetch = savedFetch;
    for (const k of keys) if (saved[k] === undefined) delete process.env[k]; else process.env[k] = saved[k];
  }
}

const get = (headers = {}, query = '') => new Request(`https://crm.example.test/apix/x${query}`, {
  headers: { Authorization: 'Bearer t', 'Sec-Fetch-Site': 'same-origin', ...headers },
});
const bytes = (n) => new Uint8Array(n).fill(7);
const file = (n = 10, headers = {}) => () => new Response(bytes(n), { status: 200, headers: {
  'Content-Type': 'image/png', 'Content-Length': String(n), 'Content-Disposition': 'inline; filename="a.png"',
  'Set-Cookie': 'x=1', 'X-Internal': 'secret', Server: 'gunicorn', ...headers } });

test('bytes pass with six headers only, three of them ours', () => withEnv({}, file(10), async calls => {
  const response = await streamPrivate(get(), [tenant, project], path, 'File');
  assert.equal(response.status, 200);
  assert.equal((await response.arrayBuffer()).byteLength, 10);
  assert.deepEqual([...response.headers.keys()].sort(), ['cache-control', 'content-disposition', 'content-length',
    'content-security-policy', 'content-type', 'vary', 'x-content-type-options']);
  assert.equal(response.headers.get('Cache-Control'), 'private, no-store');
  assert.equal(response.headers.get('X-Content-Type-Options'), 'nosniff');
  assert.equal(response.headers.get('Content-Security-Policy'), "sandbox; default-src 'none'");
  assert.equal(new URL(calls[0].url).pathname, path);
  assert.equal(new URL(calls[0].url).search, '');
  assert.deepEqual(calls[0].init.headers, { Authorization: 'Bearer t', Accept: '*/*' });
  assert.equal(calls[0].init.redirect, 'error');
}));

test('Range and every other request header stay behind; a query is refused', () => withEnv({}, file(4), async calls => {
  await streamPrivate(get({ Range: 'bytes=0-1', Cookie: 'c=1' }), [tenant, project], path, 'File');
  assert.equal(calls[0].init.headers.Range, undefined);
  assert.equal((await streamPrivate(get({}, '?download=1'), [tenant, project], path, 'File')).status, 400);
}));

test('admission: profile, own tenant, bearer, same origin; never in preview or production', () => withEnv({}, file(4), async calls => {
  const other = '33333333-3333-4333-8333-333333333333';
  assert.equal((await streamPrivate(get(), [other, project], path, 'File')).status, 404);
  assert.equal((await streamPrivate(get(), ['nope', project], path, 'File')).status, 404);
  assert.equal((await streamPrivate(get({ Authorization: '' }), [tenant, project], path, 'File')).status, 401);
  assert.equal((await streamPrivate(get({ 'Sec-Fetch-Site': 'cross-site' }), [tenant, project], path, 'File')).status, 403);
  for (const stage of ['rc', 'production']) {
    process.env.CRM_WEB_STAGE = stage;
    assert.equal((await streamPrivate(get(), [tenant, project], path, 'File')).status, 404);
  }
  assert.equal(calls.length, 0);
}));

test('Django refusals map to plain answers', async () => {
  for (const [status, expected] of [[401, 401], [403, 403], [404, 404], [410, 404], [413, 413], [429, 503], [500, 503], [302, 503]]) {
    await withEnv({}, () => new Response('x', { status }), async () => {
      const response = await streamPrivate(get(), [tenant, project], path, 'File');
      assert.equal(response.status, expected, String(status));
      assert.equal(response.headers.get('Cache-Control'), 'private, no-store');
    });
  }
  await withEnv({}, () => { throw new TypeError('down'); }, async () => {
    assert.equal((await streamPrivate(get(), [tenant, project], path, 'File')).status, 503);
  });
});

test('the cap holds on the header and mid-stream', async () => {
  await withEnv({}, file(11), async () => {
    assert.equal((await streamPrivate(get(), [tenant, project], path, 'File', { maxBytes: 10 })).status, 413);
  });
  // No length, or a lying one: the stream fails past the cap instead of passing more.
  await withEnv({}, () => new Response(new ReadableStream({ start(c) { c.enqueue(bytes(6)); c.enqueue(bytes(6)); c.close(); } }),
    { status: 200, headers: { 'Content-Type': 'application/pdf' } }), async () => {
    const response = await streamPrivate(get(), [tenant, project], path, 'File', { maxBytes: 10 });
    assert.equal(response.status, 200);
    await assert.rejects(response.arrayBuffer());
  });
});

test("the browser's abort reaches the upstream fetch", () => withEnv({}, file(4), async calls => {
  const abort = new AbortController();
  const request = new Request('https://crm.example.test/apix/x', { headers: { Authorization: 'Bearer t' }, signal: abort.signal });
  await streamPrivate(request, [tenant, project], path, 'File');
  const signal = calls[0].init.signal;
  assert.equal(signal.aborted, false);
  abort.abort();
  assert.equal(signal.aborted, true);
}));

test('unsafe header values are dropped, not passed', () => withEnv({}, file(4, { 'Content-Disposition': 'inline; filename="a\u0001.png"' }), async () => {
  const response = await streamPrivate(get(), [tenant, project], path, 'File');
  assert.equal(response.headers.get('Content-Disposition'), 'attachment');
}));
