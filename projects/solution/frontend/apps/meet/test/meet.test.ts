import assert from 'node:assert/strict';
import { test } from 'node:test';
import { pageHeaders } from '../app/_lib/headers.ts';
import { forwardJoin, SLUG } from '../app/_lib/join.ts';
import { meetSettings } from '../app/_lib/settings.ts';

const env = { CRM_MEET_BRAND: 'Harbour Homes', CRM_MEET_ORIGIN: 'https://meet.example.com', CRM_MEET_DJANGO: 'http://crm-django:8000', CRM_MEET_MEDIA: 'wss://rtc.example.com' };
const settings = meetSettings(env)!;
const slug = 'abcdefghijk2';
const claim = 'c'.repeat(43);
const ask = (body: unknown = {}, headers: Record<string, string> = {}, at = `https://meet.example.com/j/api/join/${slug}`) =>
  new Request(at, { method: 'POST', headers: { origin: env.CRM_MEET_ORIGIN, 'content-type': 'application/json', ...headers }, body: typeof body === 'string' ? body : JSON.stringify(body) });
function django(answer: Response) {
  const calls: { url: string; init: RequestInit }[] = [];
  const send = (async (url: string, init: RequestInit) => { calls.push({ url, init }); return answer; }) as unknown as typeof fetch;
  return { calls, send };
}

test('settings are whole or absent', () => {
  assert.deepEqual(settings, { brand: 'Harbour Homes', origin: env.CRM_MEET_ORIGIN, django: env.CRM_MEET_DJANGO, media: env.CRM_MEET_MEDIA });
  for (const [name, bad] of [['CRM_MEET_BRAND', ' '], ['CRM_MEET_ORIGIN', 'http://meet.example.com'], ['CRM_MEET_ORIGIN', 'https://meet.example.com/'], ['CRM_MEET_DJANGO', 'https://crm.example.com'],
    ['CRM_MEET_DJANGO', 'http://crm-django:8000/x'], ['CRM_MEET_MEDIA', 'ws://rtc.example.com'], ['CRM_MEET_MEDIA', "wss://rtc.example.com 'unsafe-inline'"], ['CRM_MEET_MEDIA', undefined]] as const) {
    assert.equal(meetSettings({ ...env, [name]: bad }), null, `${name}=${bad}`);
  }
});
test('a link is what the server makes, nothing else', () => {
  assert.ok(SLUG.test(slug));
  for (const bad of ['', 'abc', 'abcdefghijkl', 'abcdefghij01', 'ABCDEFGHIJK2', `${slug}x`, '../../admin1']) assert.ok(!SLUG.test(bad), bad);
});
test('a join goes to one place with one field, and the guest’s address with it', async () => {
  const { calls, send } = django(Response.json({ state: 'waiting' }));
  const answer = await forwardJoin(ask({ claim }, { cookie: 'a=b', authorization: 'Bearer x', 'x-forwarded-for': '203.0.113.7, 10.0.0.2', 'cf-connecting-ip': '203.0.113.7' }), slug, settings, send);
  assert.equal(answer.status, 200);
  assert.deepEqual(await answer.json(), { state: 'waiting' });
  assert.equal(calls[0]!.url, `http://crm-django:8000/calls/join/${slug}/`);
  assert.equal(calls[0]!.init.body, JSON.stringify({ claim }));
  assert.deepEqual([...(calls[0]!.init.headers as Headers).keys()].sort(), ['accept', 'cf-connecting-ip', 'content-type', 'x-forwarded-for', 'x-forwarded-proto']);
});
test('nothing malformed reaches the server', async () => {
  const { calls, send } = django(Response.json({}));
  const wrong: [Request, string?, (typeof settings | null)?][] = [
    [ask({}, { origin: 'https://evil.example' })], [ask({}, { 'content-type': 'text/plain' })], [ask({ claim: 'short' })], [ask({ name: 'Anna' })], [ask([])], [ask('{')], [ask('x'.repeat(3000))],
    [ask({}, {}, `https://meet.example.com/j/api/join/${slug}?a=1`)], [ask(), 'nope'], [ask(), slug, null],
  ];
  for (const [request, at = slug, deployment = settings] of wrong) assert.equal((await forwardJoin(request, at, deployment, send)).status, 403);
  assert.equal(calls.length, 0);
});
test('refusals read alike, whatever the server said', async () => {
  for (const [given, said] of [[403, 403], [404, 403], [400, 403], [429, 429], [500, 503]] as const) {
    const answer = await forwardJoin(ask(), slug, settings, django(Response.json({ detail: 'secret reason' }, { status: given })).send);
    assert.equal(answer.status, said);
    assert.equal(await answer.text(), '{}');
  }
  const down = await forwardJoin(ask(), slug, settings, (async () => { throw new Error('down'); }) as unknown as typeof fetch);
  assert.equal(down.status, 503);
});
test('the browser may reach this page and the media server only', () => {
  const policy = pageHeaders('abc', settings.media)['Content-Security-Policy']!;
  assert.match(policy, /connect-src 'self' wss:\/\/rtc\.example\.com https:\/\/rtc\.example\.com;/);
  assert.match(policy, /default-src 'none'/);
  assert.match(policy, /frame-ancestors 'none'/);
  assert.doesNotMatch(policy, /unsafe-eval|script-src[^;]*unsafe-inline/);
});
