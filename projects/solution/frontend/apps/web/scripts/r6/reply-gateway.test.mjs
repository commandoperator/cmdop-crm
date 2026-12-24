// The routes of an answer stay closed in production until the deployment switches sending on, and then
// forward and return exactly what is named.
import assert from 'node:assert/strict';
import test from 'node:test';
import { POST as open } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/threads/[source_id]/reply/route.ts';
import { GET as body } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/threads/[source_id]/route.ts';
import { GET as draft } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/inquiries/[source_id]/draft/route.ts';
import { POST as save } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/inquiries/[source_id]/draft/revisions/route.ts';
import { POST as review } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/inquiries/[source_id]/review/route.ts';
import { POST as confirm } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/inquiries/[source_id]/confirm/route.ts';
import { GET as receipt } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/inquiries/[source_id]/receipts/[intent_id]/route.ts';
import { deliveryOf, sameLetter } from '../../app/_workspace/reply-rules.ts';

const [tenant, project, source, other] = ['1', '2', '4', '6'].map(n => `${n.repeat(8)}-1111-4111-8111-111111111111`);
const context = { params: Promise.resolve({ tenant_id: tenant, project_id: project, source_id: source, intent_id: other }) };
const ask = (route, method, sent) => route(new Request('https://crm.example.test/x', {
  method, body: sent && JSON.stringify(sent), headers: { Authorization: 'Bearer t', 'Content-Type': 'application/json', 'Sec-Fetch-Site': 'same-origin' } }), context);

async function production(replies, answer, run) {
  const names = ['CRM_WEB_STAGE', 'CRM_WEB_PROFILE', 'CRM_WEB_TENANT_ID', 'CRM_WEB_REPLIES'], before = names.map(name => process.env[name]);
  const real = globalThis.fetch, calls = [];
  delete process.env.CRM_WEB_TENANT_ID; process.env.CRM_WEB_STAGE = 'production'; process.env.CRM_WEB_PROFILE = 'saas';
  if (replies) process.env.CRM_WEB_REPLIES = replies; else delete process.env.CRM_WEB_REPLIES;
  globalThis.fetch = async (url, init) => { calls.push([new URL(url).pathname, init.body]); return answer; };
  try { return await run(calls); } finally {
    globalThis.fetch = real;
    names.forEach((name, i) => { if (before[i] === undefined) delete process.env[name]; else process.env[name] = before[i]; });
  }
}

test('without the switch every route of a reply is absent and Django is not asked', async () => {
  for (const value of [undefined, '1', 'true', 'disabled']) await production(value, Response.json({}), async calls => {
    for (const [route, method, sent] of [[open, 'POST', {}], [draft, 'GET'], [save, 'POST', { operationId: other, expectedNumber: 0, body: 'x' }],
      [review, 'POST', { revisionId: other, requestId: other }], [confirm, 'POST', { revisionId: other, ticketId: other }], [receipt, 'GET']])
      assert.equal((await ask(route, method, sent)).status, 404);
    assert.deepEqual(calls, []);
  });
});

test('opening names only the conversation and returns only the reply source', () =>
  production('enabled', Response.json({ sourceId: source, replySourceId: other, to: 'dropped' }), async calls => {
    const answer = await ask(open, 'POST', {});
    assert.equal(answer.status, 200);
    assert.deepEqual(await answer.json(), { sourceId: source, replySourceId: other });
    assert.deepEqual(calls, [[`/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/reply/`, '{}']]);
    assert.equal((await ask(open, 'POST', { to: 'x@example.test' })).status, 400);
    assert.equal(calls.length, 1);
  }));

test('a refusal is said in our words, an unknown reason is not passed on', async () => {
  await production('enabled', Response.json({ reason: 'do_not_contact' }, { status: 422 }), async () => {
    const answer = await ask(open, 'POST', {});
    assert.equal(answer.status, 422);
    assert.equal((await answer.json()).reason, 'do_not_contact');
  });
  await production('enabled', Response.json({ reason: 'something else' }, { status: 422 }), async () => {
    assert.equal((await ask(open, 'POST', {})).status, 503);
  });
});

test('the page may offer an answer only when both the gateway and Django say so', async () => {
  const mail = mayReply => Response.json({ sourceId: source, state: 'ready', truncated: false, messages: [], mayReply });
  for (const [replies, said, shown] of [['enabled', true, true], ['enabled', false, false], ['enabled', undefined, false], [undefined, true, false]])
    await production(replies, mail(said), async () => assert.equal((await (await ask(body, 'GET')).json()).mayReply, shown));
});

test('"Sent" is only what was found in the mailbox, and a second check must show the same letter', () => {
  assert.deepEqual(['queued', 'claimed', 'pending_provider', 'held', 'canceled', 'sent'].map(deliveryOf), ['sending', 'sending', 'sending', 'unconfirmed', 'failed', 'sent']);
  const letter = { revisionId: other, sender: 'a@example.test', to: ['b@example.test'], cc: [], bcc: [], subject: 'Re: x', body: 'Yes' };
  assert.equal(sameLetter(letter, { ...letter }), true);
  for (const change of [{ to: ['c@example.test'] }, { bcc: ['c@example.test'] }, { body: 'Yes.' }, { subject: 'Re: y' }, { sender: 'd@example.test' }])
    assert.equal(sameLetter(letter, { ...letter, ...change }), false);
});
