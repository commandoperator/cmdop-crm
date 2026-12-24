import assert from 'node:assert/strict';
import test from 'node:test';
import { previewOrigins, productionDjango, productionOrigin } from '@reforms-crm/deployment-profiles';
import { GET, POST } from '../../app/cfg/accounts/[...operation]/route.ts';
import { liveSignInFromPreview } from '../../app/_lib/sign-in-transport.ts';

test('private preview accounts forwards only scoped methods with the configured origin', async t => {
  const origin = previewOrigins[1];
  process.env.CRM_WEB_STAGE = 'rc';
  process.env.CRM_WEB_PUBLIC_ORIGIN = origin;
  assert.equal(liveSignInFromPreview(), null);
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push([url, init]);
    return Response.json({ ok: true });
  });
  const invoke = (operation, method, from = origin, body = '{}') => {
    const req = new Request(origin + '/cfg/accounts/' + operation, {
      method, headers: { origin: from, 'content-type': 'application/json', Authorization: 'Bearer test' },
      body: method === 'POST' ? body : undefined,
    });
    return (method === 'POST' ? POST : GET)(req, {params: Promise.resolve({operation: operation.split('/')})});
  };
  assert.equal((await invoke('token', 'POST')).status, 200);
  assert.equal((await invoke('workspace', 'GET')).status, 200);
  assert.equal((await invoke('profile/delete', 'POST')).status, 404);
  assert.equal((await invoke('token', 'POST', 'https://another.invalid')).status, 403);
  assert.equal((await invoke('token', 'POST', origin, 'a'.repeat(8200))).status, 413);
  assert.equal((await invoke('token', 'GET')).status, 404);
  process.env.CRM_WEB_STAGE = 'production';
  assert.equal((await invoke('token', 'POST')).status, 404);
  assert.deepEqual(calls.map(([url]) => url), ['http://django:8000/cfg/accounts/token/', 'http://django:8000/cfg/accounts/workspace/']);
});

test('public preview can link to the live sign-in but only accepts local test account logins', async t => {
  const origin = previewOrigins[0];
  const live = productionOrigin;
  process.env.CRM_WEB_STAGE = 'rc';
  process.env.CRM_WEB_PUBLIC_ORIGIN = origin;
  assert.equal(liveSignInFromPreview(), live);
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push([url, init.headers.get('Origin')]);
    return Response.json({ ok: true });
  });
  const post = (operation, from = origin) => POST(new Request(origin + '/cfg/accounts/' + operation, {
    method: 'POST', headers: {origin: from, 'content-type': 'application/json'}, body: '{}',
  }), {params: Promise.resolve({operation: operation.split('/')})});
  assert.equal((await post('token')).status, 200);
  assert.equal((await post('token', live)).status, 403);
  for (const path of ['oauth/google/authorize', 'oauth/google/callback', 'otp/request', 'otp/verify']) {
    assert.equal((await post(path)).status, 404);
  }
  assert.deepEqual(calls, [['http://django:8000/cfg/accounts/token/', origin]]);
  process.env.CRM_WEB_PUBLIC_ORIGIN = origin + '.invalid';
  assert.equal(liveSignInFromPreview(), null);
});

test('production delegates OAuth to Django-CFG on the registered origin', async t => {
  const origin = productionOrigin;
  process.env.CRM_WEB_STAGE = 'production';
  process.env.CRM_WEB_PUBLIC_ORIGIN = origin;
  assert.equal(liveSignInFromPreview(), null);
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push([url, init.headers.get('Origin')]);
    return Response.json({ ok: true });
  });
  const post = (operation, from = origin) => POST(new Request(origin + '/cfg/accounts/' + operation, {
    method: 'POST', headers: {origin: from, 'content-type': 'application/json'}, body: '{}',
  }), {params: Promise.resolve({operation: operation.split('/')})});
  for (const path of ['oauth/google/authorize', 'oauth/google/callback']) {
    assert.equal((await post(path)).status, 200);
    assert.equal((await post(path, previewOrigins[0])).status, 403);
  }
  assert.equal((await post('oauth/disconnect')).status, 404);
  assert.equal((await post('token')).status, 404);
  assert.deepEqual(calls, ['authorize', 'callback'].map(action => [
    productionDjango + '/cfg/accounts/oauth/google/' + action + '/', origin,
  ]));
});

test('production preserves the Django-CFG OTP lockout delay only on a 429 verification response', async t => {
  const origin = productionOrigin;
  process.env.CRM_WEB_STAGE = 'production';
  process.env.CRM_WEB_PUBLIC_ORIGIN = origin;
  const locked = { error_code: 'otp_locked', retry_after: 52 };
  let delay = '52';
  let status = 429;
  t.mock.method(globalThis, 'fetch', async () => Response.json(locked, {
    status, headers: { 'Retry-After': delay, 'X-Internal': 'private' },
  }));
  const post = (operation = 'otp/verify') => POST(new Request(origin + '/cfg/accounts/' + operation, {
    method: 'POST', headers: { origin, 'content-type': 'application/json' }, body: '{}',
  }), { params: Promise.resolve({ operation: operation.split('/') }) });

  const reply = await post();
  assert.equal(reply.status, 429);
  assert.equal(reply.headers.get('retry-after'), '52');
  assert.equal(reply.headers.get('x-internal'), null);
  assert.equal(reply.headers.get('cache-control'), 'private, no-store');
  assert.deepEqual(await reply.json(), locked);
  assert.equal((await post('oauth/google/callback')).headers.get('retry-after'), null);
  status = 401;
  assert.equal((await post()).headers.get('retry-after'), null);
  status = 429;
  for (delay of ['-5', '1.5', '2, 7', 'Later']) {
    assert.equal((await post()).headers.get('retry-after'), null);
  }
});
