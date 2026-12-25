// Calls: closed without the switch; fixed paths and exact bodies; answers rebuilt field by field, so a token or a link of another shape never reaches the page.
import assert from 'node:assert/strict';
import test from 'node:test';
import { productionDjango } from '@reforms-crm/deployment-profiles';
import * as calls from '../../app/apix/crm/_shared/calls.mjs';
import { detailView, rowView } from '../../app/_workspace/calls-view.ts';

const tenant = '11111111-1111-4111-8111-111111111111', project = '22222222-2222-4222-8222-222222222222';
const room = '33333333-3333-4333-8333-333333333333', person = '44444444-4444-4444-8444-444444444444';
const base = `/apix/crm/tenants/${tenant}/projects/${project}/calls/`;
const at = { tenant_id: tenant, project_id: project }, one = { ...at, room_id: room };
const link = 'https://meet.example.com/j/abcdefghijk2';
const row = { roomId: room, title: 'Intro', state: 'open', recorded: false, personal: true, createdAt: '2026-12-25T10:00:00Z', closedAt: null, seats: 1, unlinkedGuests: 0, people: ['Anna'] };
const seat = { seatId: person, role: 'guest', kind: 'client', name: 'Anna', email: null, phone: null, contactId: person, suggestions: [], joinedAt: '2026-12-25T10:01:00Z' };
const detail = { roomId: room, title: '', state: 'open', recorded: false, linkEnabled: true, joinUrl: link, personal: { contactId: person, name: 'Anna', expiresAt: '2027-01-01T10:00:00Z' }, createdAt: row.createdAt, closedAt: null, seats: [seat] };
const started = { roomId: room, slug: 'abcdefghijk2', joinUrl: link, personal: true, personalExpiresAt: '2027-01-01T10:00:00Z', recorded: false };
const entered = { state: 'joined', token: 'aa.bb.cc', serverUrl: 'wss://rtc.example.com', identity: 'staff:1' };

async function on(answer, run, { host = 'enabled', status = 200 } = {}) {
  const saved = { stage: process.env.CRM_WEB_STAGE, host: process.env.CRM_WEB_CALLS_HOST, fetch: globalThis.fetch }, sent = [];
  process.env.CRM_WEB_STAGE = 'production';
  process.env.CRM_WEB_CALLS_HOST = host;
  globalThis.fetch = async (url, init = {}) => { sent.push({ url: String(url), method: init.method ?? 'GET', body: init.body }); return Response.json(answer, { status }); };
  try { return await run(sent); } finally {
    globalThis.fetch = saved.fetch;
    for (const [name, value] of [['CRM_WEB_STAGE', saved.stage], ['CRM_WEB_CALLS_HOST', saved.host]]) if (value === undefined) delete process.env[name]; else process.env[name] = value;
  }
}
const get = tail => new Request(`https://crm.example.test${base}${tail}`, { headers: { Authorization: 'Bearer t' } });
const post = (tail, body, headers = {}) => new Request(`https://crm.example.test${base}${tail}`, { method: 'POST', body: JSON.stringify(body),
  headers: { Authorization: 'Bearer t', 'Content-Type': 'application/json', 'Sec-Fetch-Site': 'same-origin', ...headers } });
const start = { title: 'Intro', contactId: person, recorded: false };

test('without the switch nothing is asked', () => on({}, async sent => {
  for (const answer of [calls.readAccess(get('access/'), at), calls.readList(get('list/'), at), calls.readDetail(get(`rooms/${room}/`), one),
    calls.startCall(post('rooms/', start), at), calls.enterCall(post(`rooms/${room}/enter/`, {}), one), calls.endCall(post(`rooms/${room}/close/`, {}), one),
    calls.releaseSeat(post(`rooms/${room}/release-seat/`, {}), one)]) assert.equal((await answer).status, 404);
  assert.equal(sent.length, 0);
}, { host: '' }));

test('each request has one place to go', async () => {
  for (const [answer, ask, expected, body] of [
    [{ available: true, canUse: true, extra: 1 }, () => calls.readAccess(get('access/'), at), 'access/', { available: true, canUse: true }],
    [{ queue: 'all', calls: [{ ...row, slug: 'dropped' }], nextCursor: null }, () => calls.readList(get('list/?queue=all'), at), 'list/?queue=all', { queue: 'all', nextCursor: null, calls: [row] }],
    [{ ...detail, secret: 'dropped' }, () => calls.readDetail(get(`rooms/${room}/`), one), `rooms/${room}/`, detail],
    [started, () => calls.startCall(post('rooms/', start), at), 'rooms/', started],
    [entered, () => calls.enterCall(post(`rooms/${room}/enter/`, {}), one), `rooms/${room}/enter/`, entered],
    [{ closed: true }, () => calls.endCall(post(`rooms/${room}/close/`, {}), one), `rooms/${room}/close/`, { closed: true }],
    [{ released: true, claim: 'x' }, () => calls.releaseSeat(post(`rooms/${room}/release-seat/`, {}), one), `rooms/${room}/release-seat/`, { released: true }],
  ]) await on(answer, async sent => {
    const response = await ask();
    assert.equal(response.status, 200, expected);
    assert.match(response.headers.get('Cache-Control'), /no-store/);
    assert.deepEqual(await response.json(), body);
    assert.deepEqual(sent.map(x => x.url), [productionDjango + base + expected]);
  });
});

test('nothing else is sent: no recording, no general link, no other query, no other site', () => on(started, async sent => {
  for (const wrong of [{ ...start, recorded: true }, { title: '', recorded: false }, { ...start, contactId: null }, { ...start, more: 1 }]) assert.equal((await calls.startCall(post('rooms/', wrong), at)).status, 400);
  assert.equal((await calls.startCall(post('rooms/', start, { 'Sec-Fetch-Site': 'cross-site' }), at)).status, 403);
  assert.equal((await calls.enterCall(post(`rooms/${room}/enter/`, { name: 'x' }), one)).status, 400);
  assert.equal((await calls.startCall(new Request(`https://crm.example.test${base}rooms/`, { method: 'POST', headers: { Authorization: 'Bearer t' } }), at)).status, 415);
  for (const query of ['?queue=mine', '?queue=all&queue=live', '?search=anna']) assert.equal((await calls.readList(get('list/' + query), at)).status, 400);
  assert.equal(sent.length, 0);
}));

test('entering and ending come without a body, as the client sends them', () => on({ closed: true }, async sent => {
  const bare = body => new Request(`https://crm.example.test${base}rooms/${room}/close/`, { method: 'POST', body, duplex: 'half', headers: { Authorization: 'Bearer t', 'Sec-Fetch-Site': 'same-origin' } });
  const stream = (...parts) => new ReadableStream({ start(out) { for (const part of parts) out.enqueue(part); out.close(); } });
  // Next hands over a stream even when nothing was sent.
  for (const body of [null, stream(), stream(new Uint8Array())]) {
    sent.length = 0;
    assert.equal((await calls.endCall(bare(body), one)).status, 200);
    assert.equal(sent[0].body, '{}');
  }
  sent.length = 0;
  assert.equal((await calls.endCall(bare(stream(new Uint8Array(), new Uint8Array([123, 125]))), one)).status, 415);
  assert.equal(sent.length, 0);
}));

test('an answer of another shape is no answer', async () => {
  for (const [answer, ask] of [
    ...[{ joinUrl: 'http://meet.example.com/j/abcdefghijk2' }, { joinUrl: 'https://meet.example.com/j/other' }, { slug: 'zzzzzzzzzzz2' }, { recorded: true }, { personal: false }].map(x => [{ ...started, ...x }, () => calls.startCall(post('rooms/', start), at)]),
    ...[{ serverUrl: 'https://rtc.example.com' }, { serverUrl: 'wss://rtc.example.com/x?y' }, { token: 'nope' }, { state: 'waiting' }].map(x => [{ ...entered, ...x }, () => calls.enterCall(post(`rooms/${room}/enter/`, {}), one)]),
    [{ ...detail, roomId: person }, () => calls.readDetail(get(`rooms/${room}/`), one)],
    [{ ...detail, joinUrl: 'javascript:alert(1)' }, () => calls.readDetail(get(`rooms/${room}/`), one)],
  ]) await on(answer, async () => assert.equal((await ask()).status, 503, JSON.stringify(answer)));
});

test('a refusal keeps its meaning and drops its words', async () => {
  for (const [status, said] of [[401, 401], [403, 403], [409, 409], [500, 503]]) await on({ detail: 'inside' }, async () => {
    const response = await calls.startCall(post('rooms/', start), at);
    assert.equal(response.status, said);
    assert.doesNotMatch(await response.text(), /inside/);
  }, { status });
});

test('the screen’s words: open is live, a call nobody joined says so', () => {
  const clock = { now: new Date('2026-12-25T12:00:00Z'), locale: 'en-GB', timeZone: 'UTC' };
  assert.deepEqual(rowView(row, clock), { id: room, title: 'Intro', people: 'Anna', time: '10:00', state: 'live', unlinkedGuests: undefined, group: 'Now' });
  assert.equal(rowView({ ...row, title: ' ' }, clock).title, 'Call at 10:00');
  assert.equal(rowView({ ...row, state: 'closed', closedAt: '2026-12-25T11:00:00Z' }, clock).state, 'unopened');
  assert.equal(rowView({ ...row, state: 'closed', seats: 2 }, { ...clock, now: new Date('2026-12-27T00:00:00Z') }).group, 'Earlier');
  assert.deepEqual([false, true].map(recorded => detailView({ ...detail, state: 'closed', recorded }, clock).state), ['ended', 'ready']);
  assert.equal(detailView({ ...detail, state: 'closed', seats: [{ ...seat, joinedAt: null }] }, clock).state, 'unopened');
});

test('only the invited person of an open call who already joined can have the seat freed', () => {
  const free = (change, on = {}) => detailView({ ...detail, ...change, seats: [{ ...seat, kind: 'client', joinedAt: '2026-12-25T10:01:00Z', ...on }] }, { now: new Date('2026-12-25T12:00:00Z') }).seats[0].canFree;
  assert.equal(free({}), true);
  assert.deepEqual([free({ state: 'closed' }), free({}, { joinedAt: null }), free({}, { kind: 'guest' }), free({}, { kind: 'staff' })], [undefined, undefined, undefined, undefined]);
});
