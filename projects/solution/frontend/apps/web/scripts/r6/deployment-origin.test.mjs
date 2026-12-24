import assert from 'node:assert/strict';
import test from 'node:test';
import { productionDjango, productionOrigin } from '@reforms-crm/deployment-profiles';
import { djangoOrigin } from '../../app/_lib/workspace-upstream.mjs';
import { forwardSignIn } from '../../app/_lib/sign-in-transport.ts';

// Production admits only the deployment's own origin and calls only its own Django.
test('production reads its origin and Django from the deployment package', async t => {
  const saved = { stage: process.env.CRM_WEB_STAGE, origin: process.env.CRM_WEB_PUBLIC_ORIGIN };
  try {
    process.env.CRM_WEB_STAGE = 'production';
    assert.equal(djangoOrigin(), productionDjango);
    const calls = [];
    t.mock.method(globalThis, 'fetch', async url => { calls.push(new URL(String(url)).origin); return Response.json({}); });
    const read = () => forwardSignIn(new Request(`${productionOrigin}/cfg/accounts/workspace`,
      { method: 'GET', headers: { Authorization: 'Bearer test' } }), 'workspace');
    process.env.CRM_WEB_PUBLIC_ORIGIN = productionOrigin;
    assert.equal((await read()).status, 200);
    for (const other of ['https://crm.example.com', `${productionOrigin}/`, productionOrigin.toUpperCase(), '']) {
      process.env.CRM_WEB_PUBLIC_ORIGIN = other;
      assert.equal((await read()).status, 404, other);
    }
    assert.deepEqual(calls, [productionDjango]);
    process.env.CRM_WEB_STAGE = 'test';
    assert.equal(djangoOrigin(), 'http://django:8000');
  } finally {
    for (const [k, v] of [['CRM_WEB_STAGE', saved.stage], ['CRM_WEB_PUBLIC_ORIGIN', saved.origin]]) {
      if (v === undefined) delete process.env[k]; else process.env[k] = v;
    }
  }
});

test('production tells Django who is asking, and nothing else about the request', async t => {
  const saved = { stage: process.env.CRM_WEB_STAGE, origin: process.env.CRM_WEB_PUBLIC_ORIGIN };
  try {
    process.env.CRM_WEB_STAGE = 'production';
    process.env.CRM_WEB_PUBLIC_ORIGIN = productionOrigin;
    let sent;
    t.mock.method(globalThis, 'fetch', async (_url, init) => { sent = Object.fromEntries(init.headers); return Response.json({}); });
    const ask = async headers => {
      sent = undefined;
      const reply = await forwardSignIn(new Request(`${productionOrigin}/cfg/accounts/otp/request`, {
        method: 'POST', headers: { origin: productionOrigin, 'content-type': 'application/json', ...headers }, body: '{}',
      }), 'otp/request');
      assert.equal(reply.status, 200);
      return sent;
    };
    const plain = { accept: 'application/json', origin: productionOrigin, 'content-type': 'application/json' };
    const hops = { 'x-forwarded-for': '203.0.113.9, 173.245.48.7', 'cf-connecting-ip': '203.0.113.9' };
    assert.deepEqual(await ask({ ...hops, 'x-real-ip': '203.0.113.9', forwarded: 'for=203.0.113.9', 'x-edge-auth': 'x',
      'x-client-key': 'x', cookie: 'a=b' }), { ...plain, ...hops });
    assert.deepEqual(await ask({ 'x-forwarded-for': '2001:db8::9', 'cf-connecting-ip': 'evil' }),
      { ...plain, 'x-forwarded-for': '2001:db8::9' });
    // A client name without a hop to check it against is not passed on.
    for (const bad of [{}, { 'cf-connecting-ip': '203.0.113.9' }, { 'x-forwarded-for': 'unknown' },
      { 'x-forwarded-for': '1'.repeat(513), 'cf-connecting-ip': '203.0.113.9' }]) assert.deepEqual(await ask(bad), plain);
  } finally {
    for (const [k, v] of [['CRM_WEB_STAGE', saved.stage], ['CRM_WEB_PUBLIC_ORIGIN', saved.origin]]) {
      if (v === undefined) delete process.env[k]; else process.env[k] = v;
    }
  }
});
