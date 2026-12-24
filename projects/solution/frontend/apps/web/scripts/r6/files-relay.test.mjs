// The web relay between the files origin and Django.
import assert from 'node:assert/strict';
import test from 'node:test';
import { relayFile } from '../../app/apix/crm/_shared/files-relay.mjs';

const token = 'eyJ0IjoiYSJ9:1vX2ab:abcdefghijklmnop';
const secret = 's'.repeat(40);

async function withEnv(env, upstream, run) {
  const keys = ['CRM_FILES_ORIGIN', 'CRM_WEB_STAGE'];
  const saved = Object.fromEntries(keys.map(k => [k, process.env[k]]));
  const savedFetch = globalThis.fetch;
  const calls = [];
  for (const k of keys) delete process.env[k];
  Object.assign(process.env, { CRM_FILES_ORIGIN: 'https://files.example.test', ...env });
  globalThis.fetch = async (url, init = {}) => { calls.push({ url: String(url), init }); return upstream(init); };
  try { return await run(calls); } finally {
    globalThis.fetch = savedFetch;
    for (const k of keys) if (saved[k] === undefined) delete process.env[k]; else process.env[k] = saved[k];
  }
}

const get = (headers = { 'X-CRM-Files-Secret': secret }, query = '', method = 'GET') =>
  new Request(`https://crm.example.test/apix/crm/files/${token}/${query}`, { method, headers: { Cookie: 's=1', ...headers } });
const file = (body = new Uint8Array(10), headers = {}) => () => new Response(body, { status: 200, headers: {
  'Content-Type': 'image/png', 'Content-Disposition': 'inline; filename="a.png"',
  'Content-Security-Policy': "sandbox; default-src 'none'", 'Set-Cookie': 'x=1', Server: 'gunicorn', ...headers } });

test('only the token and the secret reach Django; only file headers come back', () => withEnv({}, file(), async calls => {
  const response = await relayFile(get(), token);
  assert.equal(response.status, 200);
  assert.equal(calls[0].url, `http://django:8000/apix/crm/files/${token}/`);
  assert.deepEqual(Object.keys(calls[0].init.headers).sort(), ['Accept', 'X-CRM-Files-Secret']);
  assert.equal(calls[0].init.redirect, 'error');
  assert.deepEqual([...response.headers.keys()].sort(), ['cache-control', 'content-disposition',
    'content-security-policy', 'content-type', 'referrer-policy', 'x-content-type-options']);
  assert.equal((await response.arrayBuffer()).byteLength, 10);
}));

test('closed without a files origin, a secret, a token shape; no query or other method', () =>
  withEnv({}, file(), async calls => {
    assert.equal((await relayFile(get({}), token)).status, 404);
    assert.equal((await relayFile(get({ 'X-CRM-Files-Secret': 'short' }), token)).status, 404);
    assert.equal((await relayFile(get(undefined, '?x=1'), token)).status, 404);
    assert.equal((await relayFile(get(undefined, '', 'POST'), token)).status, 404);
    assert.equal((await relayFile(get(), 'bad/token')).status, 404);
    process.env.CRM_FILES_ORIGIN = '';
    assert.equal((await relayFile(get(), token)).status, 404);
    assert.equal(calls.length, 0);
  }));

test('Django refusals keep their meaning without their words; the cap cuts the stream', async () => {
  for (const [status, expected] of [[404, 404], [410, 410], [413, 413], [503, 503], [500, 404], [401, 404]]) {
    await withEnv({}, () => new Response('internal detail', { status }), async () => {
      const response = await relayFile(get(), token);
      assert.equal(response.status, expected, String(status));
      assert.doesNotMatch(await response.text(), /internal/);
    });
  }
  await withEnv({}, file(new Uint8Array(2000)), async () => {
    const response = await relayFile(get(), token, { maxBytes: 1000 });
    await assert.rejects(response.arrayBuffer());
  });
});
