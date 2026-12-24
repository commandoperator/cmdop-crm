/** The assistant of a production deployment: five reads and three commands, one switch, one digest. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';
import { GET, POST, PUT } from '../../app/api/apix/crm/[...path]/route.ts';
import { approvedAssistantSha256, assistantOperations } from '../../app/_lib/gateway/assistant-operations.mjs';

const tenant = '11111111-1111-4111-8111-111111111111', project = '22222222-2222-4222-8222-222222222222';
const thread = '33333333-3333-4333-8333-333333333333', run = '44444444-4444-4444-8444-444444444444';
const next = '55555555-5555-4555-8555-555555555555', commandId = '66666666-6666-4666-8666-666666666666';
const origin = 'https://crm.example.test', base = `/api/apix/crm/tenants/${tenant}/projects/${project}/assistant/`;
const on = { CRM_WEB_PROFILE: 'saas', CRM_WEB_TENANT_ID: tenant, CRM_WEB_PUBLIC_ORIGIN: origin, CRM_WEB_STAGE: 'production',
  CRM_WEB_PROXY_VISITOR_SECRET: 'fixture-only-token-never-use-production-0123456789', CRM_WEB_ASSISTANT: 'enabled' };
const started = { id: run, threadId: thread, question: 'Who waits?', state: 'running', lastSeq: 1, createdAt: '2026-12-22T10:00:00Z',
  events: [{ seq: 1, kind: 'status', data: { state: 'running' } }], approvals: [] };
const question = { commandId, threadId: null, question: 'Who waits?', focus: null };

function setup(t, change = {}, answer = started, status = 200) {
  const env = { ...on, ...change }, before = Object.fromEntries(Object.keys(env).map(key => [key, process.env[key]]));
  for (const [key, value] of Object.entries(env)) if (value === undefined) delete process.env[key]; else process.env[key] = value;
  t.after(() => { for (const [key, value] of Object.entries(before)) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json(answer, { status }));
}
const send = (tail, body, headers = {}, method = 'POST') => new Request(origin + base + tail, { method, body: JSON.stringify(body),
  headers: { Origin: origin, Authorization: 'Bearer synthetic.jwt.token', 'Content-Type': 'application/json', Accept: 'application/json', ...headers } });
const read = tail => new Request(origin + base + tail, { headers: { Authorization: 'Bearer synthetic.jwt.token', Accept: 'application/json' } });

test('eight operations under the reviewed digest', () => {
  assert.deepEqual(assistantOperations.map(x => `${x.method} ${x.operationId.slice(14)}`),
    ['GET access', 'GET threads', 'GET thread', 'GET events', 'GET proposal', 'POST ask', 'POST stop', 'POST decide']);
  assert.equal(reviewedOperationDigest(assistantOperations), approvedAssistantSha256);
});

test('a proposal is read by its own id, once, and only where the assistant is on', async t => {
  const proposal = { id: next, runId: run, kind: 'note', title: 'Note on Ann', targetKind: 'lead', targetId: thread, createdAt: '2026-12-22T10:00:00Z',
    payload: { text: 'Prefers mornings', mixed: false, sources: [{ kind: 'lead', id: thread }] } };
  const fetcher = setup(t, {}, proposal), reply = await GET(read(`proposals/${next}/`));
  assert.equal(reply.status, 200); assert.deepEqual(await reply.json(), proposal);
  // Next takes a final slash away before the route sees the address.
  assert.equal((await GET(read(`proposals/${next}`))).status, 200);
  for (const call of fetcher.mock.calls) assert.match(String(call.arguments[0]), new RegExp(`/assistant/proposals/${next}/$`));
  for (const tail of [`proposals/${thread}/`, `proposals/${next}/?x=1`, 'proposals/', `proposals/${next}/apply/`]) assert.notEqual((await GET(read(tail))).status, 200, tail);
  assert.equal(fetcher.mock.callCount(), 3);
  process.env.CRM_WEB_ASSISTANT = 'off';
  assert.equal((await GET(read(`proposals/${next}/`))).status, 404);
  assert.equal(fetcher.mock.callCount(), 3);
});

test('ask, stop and decide reach the deployment\'s own Django once each', async t => {
  const fetcher = setup(t);
  for (const [tail, body] of [['threads/', question], ...['deal', 'lead', 'thread'].map(kind => ['threads/', { ...question, focus: { kind, id: next } }]), ['threads', { ...question, threadId: thread, focus: { kind: 'contact', id: next } }],
    [`runs/${run}/stop/`, { commandId }], [`runs/${run}/decide`, { commandId, approval: 'a1', decision: 'allow' }]]) {
    const reply = await POST(send(tail, body)), call = fetcher.mock.calls.at(-1).arguments;
    assert.equal(reply.status, 200, `${tail} ${await reply.clone().text()}`);
    assert.deepEqual(await reply.json(), started);
    assert.match(String(call[0]), new RegExp(`/apix/crm/tenants/${tenant}/projects/${project}/assistant/${tail.replace(/\/$/, '')}/$`));
  }
  assert.equal(fetcher.mock.callCount(), 7);
});

test('the longest question passes, whatever its characters', async t => {
  const fetcher = setup(t);
  for (const text of ['"'.repeat(16384), 'я'.repeat(8192), 'line\n'.repeat(3276)]) {
    const reply = await POST(send('threads/', { ...question, question: text })); assert.equal(reply.status, 200, await reply.text());
  }
  assert.equal((await POST(send('threads/', { ...question, question: 'я'.repeat(8193) }))).status, 400);
  assert.equal(fetcher.mock.callCount(), 3);
});

test('nothing else is sent', async t => {
  const fetcher = setup(t), code = async (...x) => (await POST(send(...x))).status;
  for (const body of [{}, { ...question, extra: 1 }, { ...question, commandId: 'x' }, { ...question, question: ' ' }, { ...question, question: 'a\u0000' },
    { ...question, focus: { kind: 'project', id: next } }, { ...question, focus: undefined }, [], null])
    assert.equal(await code('threads/', body), 400, JSON.stringify(body));
  assert.equal(await code(`runs/${run}/decide/`, { commandId, approval: 'a1', decision: 'always' }), 400);
  assert.equal(await code('threads/', question, { Origin: 'https://other.example.test' }), 403);
  assert.equal(await code('threads/', question, { Authorization: '' }), 401);
  assert.equal(await code('threads/', question, { 'Content-Type': 'text/plain' }), 415);
  for (const tail of ['access/', `threads/${thread}/`, `runs/${run}/events/`, `runs/${run}/apply/`, `proposals/${next}/`, 'threads/?x=1'])
    assert.equal(await code(tail, question), 404, tail);
  assert.equal((await POST(new Request(send('threads/', question).url.replace(tenant, next), send('threads/', question)))).status, 404);
  assert.equal((await PUT(send('threads/', question, {}, 'PUT'))).status, 404);
  assert.equal(fetcher.mock.callCount(), 0);
});

test('an answer for another run, another conversation or with unknown parts is not shown', async t => {
  for (const [tail, body, answer] of [[`runs/${run}/stop/`, { commandId }, { ...started, id: next }],
    ['threads/', { ...question, threadId: thread }, { ...started, threadId: next }],
    ['threads/', question, { ...started, events: [{ seq: 1, kind: 'shell', data: { command: 'ls' } }] }],
    ['threads/', question, { ...started, state: 'answered' }]]) {
    const fetcher = setup(t, {}, answer); assert.equal((await POST(send(tail, body))).status, 503); fetcher.mock.restore();
  }
});

test('refusals keep their meaning and lose the server\'s words', async t => {
  for (const [status, seen] of [[400, 400], [401, 401], [403, 403], [404, 403], [409, 409], [500, 503]]) {
    const fetcher = setup(t, {}, { detail: 'secret detail' }, status), reply = await POST(send('threads/', question));
    assert.equal(reply.status, seen); assert.doesNotMatch(await reply.text(), /secret/); fetcher.mock.restore();
  }
});

test('a reached limit says when to ask again, and only as a plain number of seconds', async t => {
  setup(t);
  for (const [given, seen] of [['3600', 3600], ['0', null], ['soon', null], ['1e9', null], ['Wed, 21 Oct 2026 07:28:00 GMT', null], [undefined, null]]) {
    t.mock.method(globalThis, 'fetch', async () => Response.json({ detail: 'internal words' }, { status: 429, headers: given ? { 'Retry-After': given } : {} }));
    const reply = await POST(send('threads/', question));
    assert.deepEqual([reply.status, reply.headers.get('Retry-After'), await reply.json()], [429, seen ? given : null, { detail: 'Assistant limit reached.', retryAfter: seen }]);
  }
});

for (const [name, change] of Object.entries({ 'no switch': { CRM_WEB_ASSISTANT: undefined }, 'another word': { CRM_WEB_ASSISTANT: 'true' }, 'another stage': { CRM_WEB_STAGE: 'rc' } })) {
  test(`off: ${name}`, async t => {
    const fetcher = setup(t, change);
    assert.equal((await POST(send('threads/', question))).status, 404);
    assert.equal((await GET(read('access'))).status, 404);
    assert.equal(fetcher.mock.callCount(), 0);
  });
}

test('the four reads answer under the same switch', async t => {
  const fetcher = setup(t, {}, { use: true, runner: 'ready', engine: 'claude' }), reply = await GET(read('access'));
  assert.deepEqual([reply.status, await reply.json()], [200, { use: true, runner: 'ready', engine: 'claude' }]);
  assert.equal(fetcher.mock.callCount(), 1);
});
