// Phase 2: in preview and production the gateway opens People reads and exactly one write,
// "Add to People" of a mail sender, and forwards only a command key to the production backend.
import { productionDjango } from '@reforms-crm/deployment-profiles';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { contactChannels } from '../../app/apix/crm/_shared/directory-card.mjs';
import { readPrivate } from '../../app/apix/crm/_shared/private-read.mjs';
import { writePrivate } from '../../app/apix/crm/_shared/private-write.mjs';

const tenant = '11111111-1111-4111-8111-111111111111';
const project = '22222222-2222-4222-8222-222222222222';
const source = '44444444-4444-4444-8444-444444444444';
const contact = '55555555-5555-4555-8555-555555555555';
const command = '66666666-6666-4666-8666-666666666666';
const senderPath = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/sender/`;

async function withStage(stage, run) {
  const saved = { stage: process.env.CRM_WEB_STAGE, profile: process.env.CRM_WEB_PROFILE, fetch: globalThis.fetch };
  const calls = [];
  process.env.CRM_WEB_STAGE = stage;
  delete process.env.CRM_WEB_PROFILE;
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method ?? 'GET', body: init.body, match: new Headers(init.headers).get("If-Match") });
    return Response.json({ sourceId: source, contactId: contact, created: true, extra: 'dropped' });
  };
  try { return await run(calls); } finally {
    globalThis.fetch = saved.fetch;
    if (saved.stage === undefined) delete process.env.CRM_WEB_STAGE; else process.env.CRM_WEB_STAGE = saved.stage;
    if (saved.profile !== undefined) process.env.CRM_WEB_PROFILE = saved.profile;
  }
}

const post = body => new Request(`https://crm.example.test${senderPath}`, {
  method: 'POST', body: JSON.stringify(body),
  headers: { Authorization: 'Bearer t', 'Content-Type': 'application/json', 'Sec-Fetch-Site': 'same-origin' },
});
const project_ = result => ({ sourceId: result.sourceId, contactId: result.contactId, created: result.created });
const write = (request, options) => writePrivate(request, [tenant, project, source], senderPath, 'People',
  ['commandId'], 'No address.', project_, options);

test('sender writes require one exact snapshot and never pass through upstream details', () =>
  withStage('production', async calls => {
    const options = { signedStages: true, senderMatch: true };
    const tag = '"' + 'a'.repeat(64) + '"';
    for (const bad of [null, '*', 'W/' + tag, tag + ', ' + tag, tag.slice(1, -1)]) {
      const request = post({ commandId: command });
      if (bad) request.headers.set('If-Match', bad);
      assert.equal((await write(request, options)).status, 412);
    }
    assert.equal(calls.length, 0);
    const valid = () => {
      const request = post({ commandId: command });
      request.headers.set('If-Match', tag);
      return request;
    };
    assert.equal((await write(valid(), options)).status, 200);
    assert.equal(calls[0].match, tag);
    assert.deepEqual(JSON.parse(calls[0].body), { commandId: command });
    await write(valid(), { signedStages: true });
    assert.equal(calls[1].match, null);
    globalThis.fetch = async () => Response.json({ detail: 'private' }, { status: 412 });
    const stale = await write(valid(), options);
    assert.equal(stale.status, 412);
    assert.equal(stale.headers.get('cache-control'), 'private, no-store');
    assert.deepEqual(await stale.json(), { detail: 'Refresh the saved sender before adding.' });
  }));

test('production forwards Add to People with only the command key to the production backend', () =>
  withStage('production', async calls => {
    const response = await write(post({ commandId: command }), { signedStages: true });
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { sourceId: source, contactId: contact, created: true });
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, `${productionDjango}${senderPath}`);
    assert.deepEqual(JSON.parse(calls[0].body), { commandId: command });
    for (const body of [{}, { commandId: command, senderEmail: 'x@example.test' }, { commandId: 'nope' }]) {
      assert.equal((await write(post(body), { signedStages: true })).status, 400);
    }
    assert.equal(calls.length, 1);
  }));

test('a write not reviewed for signed stages stays closed in production, and integration needs its fixture', async () => {
  await withStage('production', async calls => {
    assert.equal((await write(post({ commandId: command }))).status, 404);
    assert.equal(calls.length, 0);
  });
  await withStage('integration', async calls => {
    assert.equal((await write(post({ commandId: command }), { signedStages: true })).status, 404);
    assert.equal(calls.length, 0);
  });
});

test('production opens People list, detail and affiliations reads and keeps unreviewed paths closed', () =>
  withStage('production', async calls => {
    const base = `/apix/crm/tenants/${tenant}/projects/${project}/directory/`;
    const get = path => readPrivate(new Request(`https://crm.example.test${path}`,
      { headers: { Authorization: 'Bearer t' } }), [tenant, project], path, 'People', body => body);
    for (const path of [`${base}contact/`, `${base}company/`, `${base}contact/${contact}/`,
                        `${base}contact/${contact}/affiliations/`]) {
      assert.notEqual((await get(path)).status, 404, path);
    }
    const opened = calls.length;
    for (const path of [`${base}contact/${contact}/restrictions/`, `${base}deal/`, `${base}company/${contact}/channels/`,
                        `${base}contact/${contact}/channels/${source}/retire/`,
                        `/apix/crm/tenants/${tenant}/projects/${'9'.repeat(8)}-9999-4999-8999-999999999999/directory/contact/`]) {
      assert.equal((await readPrivate(new Request(`https://crm.example.test${path}`, { headers: { Authorization: 'Bearer t' } }),
        [tenant, project], path, 'People', body => body)).status, 404, path);
    }
    assert.equal(calls.length, opened);
  }));

test('signed stages scope contact channels to the exact contact and reject parameters before a read', async () => {
  for (const stage of ['rc', 'production']) await withStage(stage, async calls => {
    const path = `/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/${contact}/channels/`;
    const read = (record, query = '', headers = { Authorization: 'Bearer t' }) =>
      readPrivate(new Request('https://crm.example.test' + path + query, { headers }),
        [tenant, project, record], path, 'Directory', () => ({ contactId: record, items: [] }));
    assert.equal((await read(source)).status, 404);
    assert.equal((await read(contact, '?after=' + command)).status, 400);
    assert.equal((await read(contact, '', {})).status, 401);
    assert.equal(calls.length, 0);
    const result = await read(contact);
    assert.equal(result.status, 200);
    assert.equal(result.headers.get('cache-control'), 'private, no-store');
    assert.equal(calls.length, 1);
    assert.equal(calls[0].method, 'GET');
    assert.equal(new URL(calls[0].url).pathname, path);
  });
});

test('channel projection drops extra fields and rejects wrong cards, malformed rows and oversized lists', () => {
  const email = { id: command, kind: 'email', value: 'Ann@example.invalid', resolved: true, revision: 1 };
  const phone = { id: source, kind: 'phone', value: '(555) 0100', resolved: false, revision: 3 };
  const read = items => contactChannels({ contactId: contact, items, doNotContact: false, mayChange: true, mayContactAgain: false, extra: 'unused' }, contact);
  assert.deepEqual(read([{ ...email, lookup: 'unused' }, phone]), { contactId: contact, items: [email, phone], doNotContact: false, mayChange: true, mayContactAgain: false });
  assert.deepEqual(read([]), { contactId: contact, items: [], doNotContact: false, mayChange: true, mayContactAgain: false });
  assert.equal(contactChannels({ contactId: contact, items: [], doNotContact: true, mayChange: false, mayContactAgain: true }, contact).doNotContact, true);
  assert.equal(contactChannels({ contactId: contact, items: [], doNotContact: false }, contact), null);
  assert.equal(contactChannels({ contactId: contact, items: [] }, contact), null);
  assert.equal(contactChannels({ contactId: command, items: [email], doNotContact: false, mayChange: true, mayContactAgain: false }, contact), null);
  assert.equal(contactChannels({ contactId: contact, items: [], doNotContact: false, mayChange: true, mayContactAgain: true }, contact), null, 'nothing to take back');
  for (const change of [{ kind: 'other' }, { resolved: false }, { id: 'bad' }, { revision: 0 },
    { value: 'value' }, { value: 'one@example.invalid\ntwo@example.invalid' }, { value: 'name@host\u202e' }])
    assert.equal(read([phone, { ...email, ...change }]), null);
  assert.equal(read([phone, email, phone]), null);
  assert.equal(read([{ ...phone, value: 'Not a phone' }]), null);
  const rows = Array.from({ length: 21 }, (_, i) => ({ ...email,
    id: command.slice(0, -2) + String(i).padStart(2, '0'), value: 'reader' + i + '@example.invalid' }));
  assert.equal(read(rows.slice(1)).items.length, 20);
  assert.equal(read(rows), null);
});

test('the sender route opts into signed stages and the thread list passes contactId', () => {
  const route = readFileSync(new URL('../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/threads/[source_id]/sender/route.ts', import.meta.url), 'utf8');
  assert.match(route, /\["commandId"\]/);
  assert.match(route, /signedStages: true, senderMatch: true/);
  const list = readFileSync(new URL('../../app/apix/crm/_shared/thread-page.ts', import.meta.url), 'utf8');
  assert.match(list, /contactId: row\.contactId/);
  const host = readFileSync(new URL('../../app/_workspace/mail-desk.tsx', import.meta.url), 'utf8');
  assert.match(host, /access\.data\?\.create/);
  assert.doesNotMatch(host, /senderEmail[^\n]*crmWorkspaceInboxThreadSender|crmWorkspaceInboxThreadSender\([^)]*senderEmail/);
});

test('production opens the V2 Settings read and its route passes only the viewer\'s own mailbox fields', () =>
  withStage('production', async calls => {
    const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/settings/`;
    const request = new Request(`https://crm.example.test${path}`, { headers: { Authorization: 'Bearer t' } });
    const response = await readPrivate(request, [tenant, project], path, 'Settings', () => ({ ok: true }));
    assert.equal(response.status, 200);
    assert.equal(calls.length, 1);
    assert.ok(calls[0].url.endsWith(path));
    const route = readFileSync(new URL('../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/settings/route.ts', import.meta.url), 'utf8');
    assert.match(route, /mailboxes\.push\(\{ provider: row\.provider, address: row\.address, read: row\.read, send: row\.send,/);
    assert.doesNotMatch(route, /row\.(?:grant|token|secret|key|members)/i);
  }));

// A record leaves People, or comes back. Production opens it; only our own words and fields pass.
const presence = body => writePrivate(post(body), [tenant, project, contact], '/p/', 'People', ['commandId', 'present:flag'], 'Used.',
  (result, sent) => result.present === sent.present ? { present: result.present } : null, { signedStages: true, inUse: { open_deal: 'In a deal.' } });

test('taking a record out sends a command and a plain true or false, and a refusal has our words', () =>
  withStage('production', async calls => {
    for (const bad of [{ commandId: command }, { commandId: command, present: 'false' }, { commandId: command, present: 0 },
      { commandId: command, present: false, name: 'x' }]) assert.equal((await presence(bad)).status, 400);
    assert.equal(calls.length, 0);
    let reply = () => Response.json({ present: false, name: 'dropped' });
    globalThis.fetch = async (url, init) => { calls.push(JSON.parse(init.body)); return reply(); };
    const done = await presence({ commandId: command, present: false });
    assert.deepEqual([done.status, await done.json(), calls], [200, { present: false }, [{ commandId: command, present: false }]]);
    reply = () => Response.json({ present: true });
    assert.equal((await presence({ commandId: command, present: false })).status, 503, 'the other state is no answer');
    reply = () => Response.json({ detail: 'Deal 7 of Dakota', reason: 'open_deal' }, { status: 422 });
    const refused = await presence({ commandId: command, present: false });
    assert.deepEqual([refused.status, await refused.json()], [422, { detail: 'In a deal.', reason: 'open_deal' }]);
    for (const reason of ['toString', 'new_reason', 7, undefined]) {
      reply = () => Response.json({ detail: 'x', reason }, { status: 422 });
      assert.equal((await presence({ commandId: command, present: false })).status, 503);
    }
  }));

test('a 422 without words of ours stays closed', () => withStage('production', async () => {
  globalThis.fetch = async () => Response.json({ detail: 'x' }, { status: 422 });
  assert.equal((await write(post({ commandId: command }), { signedStages: true })).status, 503);
}));

test('the presence route opens in signed stages for the two kinds only', () => {
  const route = readFileSync(new URL('../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/directory/[kind]/[record_id]/presence/route.ts', import.meta.url), 'utf8');
  assert.match(route, /if \(!KINDS\.has\(kind\)\)/);
  assert.match(route, /result\?\.id !== record \|\| result\.kind !== kind/);
  assert.match(route, /signedStages: true/);
});

test('the reason a person stays comes from a 422 only', async () => {
  const { keptBecause } = await import('../../app/_workspace/kept-because.ts');
  const error = (statusCode, response) => Object.assign(new Error('x'), { name: 'APIError', statusCode, response });
  assert.equal(keptBecause(error(422, { reason: 'do_not_contact' })), 'marked');
  assert.equal(keptBecause(error(422, { reason: 'open_deal' })), 'in-deal');
  for (const other of [error(422, null), error(422, { reason: 'x' }), error(503, { reason: 'open_deal' }), new Error('x'), null]) assert.equal(keptBecause(other), null);
});

test('done sends a flag and the time seen, and opens in signed stages', () => withStage('production', async calls => {
  const done = body => writePrivate(post(body), [tenant, project, source], '/d/', 'Inbox', ['done:flag', 'seen:text'], 'x',
    result => ({ done: result.done }), { signedStages: true });
  for (const bad of [{ done: true }, { done: 1, seen: 'x' }, { done: true, seen: 5 }]) assert.equal((await done(bad)).status, 400);
  globalThis.fetch = async (url, init) => { calls.push(JSON.parse(init.body)); return Response.json({ done: true, sourceId: source }); };
  assert.deepEqual(await (await done({ done: true, seen: '2026-12-22T10:00:00Z' })).json(), { done: true });
  assert.deepEqual(calls, [{ done: true, seen: '2026-12-22T10:00:00Z' }]);
  const route = readFileSync(new URL('../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/threads/[source_id]/done/route.ts', import.meta.url), 'utf8');
  assert.match(route, /signedStages: true/);
}));

test('snooze sends one day and the time seen, and opens in signed stages', () => withStage('production', async calls => {
  const put = body => writePrivate(post(body), [tenant, project, source], '/z/', 'Inbox', ['day:day', 'seen:text'], 'x',
    result => ({ wakeOn: result.wakeOn }), { signedStages: true });
  for (const bad of [{ day: '2026-12-30' }, { day: 'monday', seen: 'x' }, { day: '2026-12-30', seen: 'x', done: true }]) assert.equal((await put(bad)).status, 400);
  globalThis.fetch = async (url, init) => { calls.push(JSON.parse(init.body)); return Response.json({ wakeOn: '2026-12-30', sourceId: source }); };
  assert.deepEqual(await (await put({ day: '2026-12-30', seen: '2026-12-22T10:00:00Z' })).json(), { wakeOn: '2026-12-30' });
  assert.deepEqual(calls, [{ day: '2026-12-30', seen: '2026-12-22T10:00:00Z' }]);
  const route = readFileSync(new URL('../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/threads/[source_id]/snooze/route.ts', import.meta.url), 'utf8');
  assert.match(route, /signedStages: true/);
}));

test('snooze speaks of the days of the person, not of the server', async () => {
  const { snoozeDays } = await import('../../app/_workspace/snooze-days.ts');
  const next = (words, today) => { const day = new Date(today + 'T00:00:00Z'); day.setUTCDate(day.getUTCDate() + (words === 'tomorrow' ? 1 : 7)); return day.toISOString().slice(0, 10); };
  const at = (day, server) => { const { today, choices } = snoozeDays(server, new Date(day + 'T05:00:00'), next); return [today, ...choices.map(c => c.label + ' ' + c.day)]; };
  assert.deepEqual(at('2026-12-24', '2026-12-24'), ['2026-12-24', 'Tomorrow 2026-12-25', 'Next week 2026-12-31']);
  assert.deepEqual(at('2026-12-24', '2026-12-23'), ['2026-12-24', 'Tomorrow 2026-12-25', 'Next week 2026-12-31'], 'early morning, the server is a day behind');
  assert.deepEqual(at('2026-12-23', '2026-12-24'), ['2026-12-24', 'Next week 2026-12-31'], 'the server is a day ahead');
});

test('a corrected name goes as PUT and a value Django refuses comes back in our words', () => withStage('production', async calls => {
  let reply = () => Response.json({ name: 'New' });
  globalThis.fetch = async (url, init) => { calls.push([init.method, JSON.parse(init.body)]); return reply(); };
  const rename = body => writePrivate(post(body), [tenant, project, source], '/n/', 'People', ['commandId', 'expectedVersion:count', 'name:text'], 'Changed.',
    result => ({ name: result.name }), { signedStages: true, method: 'PUT', maxBytes: 2048, invalid: 'Not a name.' });
  const body = { commandId: command, expectedVersion: 3, name: 'New' };
  assert.deepEqual(await (await rename(body)).json(), { name: 'New' });
  assert.deepEqual(calls, [['PUT', body]]);
  reply = () => Response.json(['Name of Dakota is unchanged.'], { status: 400 });
  const refused = await rename(body);
  assert.deepEqual([refused.status, await refused.json()], [400, { detail: 'Not a name.' }]);
  reply = () => Response.json({ detail: 'x' }, { status: 409 });
  assert.deepEqual(await (await rename(body)).json(), { detail: 'Changed.' });
}));
