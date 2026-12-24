import assert from 'node:assert/strict';
import { test } from 'node:test';

import { doorFor, guestFormProblem, nameFromToken, readJoinAnswer } from '../src/door.ts';

const b64 = (value: object) => Buffer.from(JSON.stringify(value)).toString('base64url');
const token = (payload: object) => `${b64({ alg: 'HS256' })}.${b64(payload)}.c2ln`;
const joined = { state: 'joined', token: token({ name: 'Anna Keller' }), serverUrl: 'wss://crm-rtc.example.invalid', identity: 'guest:abc' };

test('a grant is read strictly; anything else is a refusal', () => {
  assert.deepEqual(readJoinAnswer(joined), joined);
  assert.deepEqual(readJoinAnswer({ ...joined, claim: 'a'.repeat(43) }), { ...joined, claim: 'a'.repeat(43) });
  assert.deepEqual(readJoinAnswer({ state: 'waiting' }), { state: 'waiting' });
  for (const bad of [null, [], 'joined', { state: 'waiting', token: 'x' }, { ...joined, serverUrl: 'ws://insecure.example' },
    { ...joined, serverUrl: 'https://crm-rtc.example.invalid' }, { ...joined, token: 'not a token' }, { ...joined, identity: 'a b' },
    { ...joined, claim: 'short' }, { ...joined, extra: 1 }, { state: 'open' }]) {
    assert.equal(readJoinAnswer(bad), null, JSON.stringify(bad));
  }
});

test('the greeting name comes from the token, or none', () => {
  assert.equal(nameFromToken(token({ name: '  Anna Keller ' })), 'Anna Keller');
  assert.equal(nameFromToken(token({ name: 'Ана Келлер' })), 'Ана Келлер');
  assert.equal(nameFromToken(token({})), null);
  assert.equal(nameFromToken(token({ name: 'x'.repeat(81) })), null);
  assert.equal(nameFromToken('a.%%%.c'), null);
  assert.equal(nameFromToken('nodots'), null);
});

test('the door: welcome, ready with the name, waiting, and one word for every refusal', () => {
  assert.deepEqual(doorFor('personal', { kind: 'none' }), { screen: 'welcome', link: 'personal' });
  assert.deepEqual(doorFor('general', { kind: 'answer', status: 200, body: joined }), { screen: 'ready', name: 'Anna Keller' });
  assert.deepEqual(doorFor('personal', { kind: 'answer', status: 200, body: { state: 'waiting' } }), { screen: 'waiting' });
  for (const status of [400, 403, 404, 500]) assert.deepEqual(doorFor('general', { kind: 'answer', status, body: { detail: 'Join unavailable.' } }), { screen: 'unavailable' });
  assert.deepEqual(doorFor('general', { kind: 'answer', status: 200, body: { state: 'joined' } }), { screen: 'unavailable' });
  assert.deepEqual(doorFor('general', { kind: 'answer', status: 429, body: null }), { screen: 'busy' });
  assert.deepEqual(doorFor('general', { kind: 'network' }), { screen: 'offline' });
});

test('the guest form is checked as the server checks it', () => {
  const ok = { name: 'Dana', email: 'dana@example.com', phone: '' };
  assert.equal(guestFormProblem(ok), null);
  assert.equal(guestFormProblem({ ...ok, phone: '+1 (555) 010-0199' }), null);
  assert.equal(guestFormProblem({ ...ok, name: '   ' }), 'name');
  assert.equal(guestFormProblem({ ...ok, name: 'x'.repeat(81) }), 'name');
  assert.equal(guestFormProblem({ ...ok, email: 'dana' }), 'email');
  assert.equal(guestFormProblem({ ...ok, phone: 'call me' }), 'phone');
  assert.equal(guestFormProblem({ ...ok, phone: '1234' }), 'phone');
});
