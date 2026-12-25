import assert from 'node:assert/strict';
import { test } from 'node:test';
import { byArrival, endOf, snapshotOf, type LivePerson } from '../src/live/snapshot.ts';

const person = (identity: string, at?: number, more: Partial<LivePerson> = {}): LivePerson => ({
  identity, name: identity, joinedAt: at === undefined ? undefined : new Date(at),
  isMicrophoneEnabled: true, isCameraEnabled: false, isScreenShareEnabled: false, ...more,
});
const facts = { title: 'Call', host: false, recorded: false, connection: 'connected' as const, self: person('me', 1), speakers: [], audioBlocked: false, deviceProblem: null };

test('people stand in the order they came, unknown arrivals last', () => {
  assert.deepEqual(byArrival([person('c'), person('b', 20), person('a', 10)]).map((p) => p.identity), ['a', 'b', 'c']);
});
test('a person without a name is a guest, and the devices are read as they are', () => {
  const room = snapshotOf({ ...facts, others: [person('x', 1, { name: ' ', isCameraEnabled: true, isMicrophoneEnabled: false, isScreenShareEnabled: true })] });
  assert.deepEqual(room.others, [{ identity: 'x', name: 'Guest', micOn: false, camOn: true, sharing: true }]);
});
test('a speaker who has left, or is oneself, does not hold the stage', () => {
  assert.deepEqual(snapshotOf({ ...facts, others: [person('a', 1)], speakers: ['gone', 'me', 'a'] }).speakers, ['a']);
});
test('the end screen: left by choice, ended by the host, else a lost connection', () => {
  assert.equal(endOf(1), 'left'); assert.equal(endOf(2), 'left');
  for (const reason of [4, 5, 10]) assert.equal(endOf(reason), 'ended');
  for (const reason of [undefined, 0, 3, 7, 99]) assert.equal(endOf(reason), 'offline');
});
