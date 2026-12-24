import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { projectSettingsRead, readSettingsBody } from '../../app/_lib/gateway/settings-read-projection.mjs';

const scope = {
  tenantId: '11111111-1111-4111-8111-111111111111',
  projectId: '22222222-2222-4222-8222-222222222222',
  viewerId: '17',
};
const change = (id, subject, key, changes) => ({
  id, subject, key, changes, at: '2026-12-15T12:00:00.123456Z', by: 'configuration',
  who: 'The configuration file', created: false, undone: false,
});
const sample = () => ({ ...scope, schema: {
  pipelines: [{ key: 'buyers', name: 'Buyers', stages: [{
    key: 'offer', name: 'Offer', outcome: 'open', weight: 65, ownerOnly: false, archived: false, deals: 7,
  }] }],
  choices: [{ field: 'area', key: 'north_bay', label: 'North Bay', enabled: true }],
  brands: [{ key: 'island', name: 'Island' }],
  sources: [{ key: 'listing', name: 'Listings', brand: 'island', sender: 'brand', replies: 'draft',
    enabled: true, autopilot: false, excludedMarkets: ['Example'], pipelineKey: 'buyers' }],
  changes: [
    change(5, 'source', 'listing', { replies: ['none', 'draft'] }),
    change(4, 'brand', 'island', { name: [null, 'Island'] }),
    change(3, 'choice', 'area/north_bay', { enabled: [false, true] }),
    change(2, 'pipeline', 'buyers', { order: [['offer', 'new'], ['new', 'offer']] }),
    change(1, 'stage', 'buyers/offer', { weight: [50, 65] }),
  ],
} });

test('Settings keeps only the V2 fields and typed before/after pairs', () => {
  const raw = sample();
  raw.token = 'private';
  raw.schema.brands[0].token = 'private';
  raw.schema.sources[0].bcc = 'private@example.invalid';
  raw.schema.pipelines[0].stages[0].internal = true;
  raw.schema.changes[0].changes.bcc = ['private', 'private'];
  raw.schema.changes[0].changes.reply_standard = [null, 'private'];
  raw.schema.changes[0].changes.weight = [0, 1]; // right field, wrong subject
  raw.schema.changes[1].changes.sending_address = [null, 'private'];
  raw.schema.changes[2].actorId = 17;
  raw.schema.changes[3].changes.other = { nested: 'private' };
  raw.schema.changes[4].changes.constructor = { internal: 'private' };
  assert.deepEqual(projectSettingsRead(raw, scope), sample());
});

test('a project read accepts missing address and instructions and drops them even if supplied', () => {
  const raw = sample();
  assert.deepEqual(projectSettingsRead(raw, scope), raw);
  raw.schema.brands[0].sendingAddress = 'private@example.com';
  raw.schema.brands[0].routing_read = true;
  raw.schema.sources[0].replyStandard = 'Private instructions';
  raw.schema.sources[0].sendingAddress = 'private@example.com';
  assert.deepEqual(projectSettingsRead(raw, scope), sample());
});

test('a hidden-only change keeps context without the address or the actor email fallback', () => {
  const raw = sample();
  const item = raw.schema.changes[0];
  item.by = 'person';
  item.who = 'private@example.invalid';
  item.changes = { bcc: ['private', 'private'] };
  const result = projectSettingsRead(raw, scope);
  assert.deepEqual(result.schema.changes[0], { ...item, who: 'Team member', changes: {} });
  assert.doesNotMatch(JSON.stringify(result), /private/);
});

test('missing or mismatched tenant, project and viewer refuse the entire read', () => {
  for (const field of Object.keys(scope)) {
    const other = { ...scope, [field]: '33333333-3333-4333-8333-333333333333' };
    assert.equal(projectSettingsRead(sample(), other), null);
    assert.equal(projectSettingsRead({ ...sample(), [field]: undefined }, scope), null);
  }
  assert.equal(projectSettingsRead(sample().schema, scope), null);
  assert.equal(projectSettingsRead(sample(), null), null);
  assert.equal(projectSettingsRead(null, scope), null);
});

test('a malformed pair, unknown subject, duplicate key or inconsistent sender refuses the entire read', () => {
  for (const mutate of [
    s => { s.changes[0].changes.replies = ['draft']; },
    s => { s.changes[0].subject = 'unreviewed'; },
    s => { s.changes[1].changes.name = [null, { secret: 1 }]; },
    s => { s.changes[2].changes.enabled = [true, 0]; },
    s => { s.changes[3].changes.order = [['new'], [{ hidden: true }]]; },
    s => { s.changes[4].changes.weight = [50, 101]; },
    s => { s.changes[4].at = 'today'; },
    s => { s.pipelines[0].stages.push(s.pipelines[0].stages[0]); },
    s => { s.sources.push(s.sources[0]); },
    s => { s.sources[0].sender = 'unreviewed'; },
    s => { s.sources[0].brand = null; },
    s => { s.sources[0].brand = 'other'; },
    s => { s.sources[0].autopilot = true; s.sources[0].enabled = false; },
    s => { s.sources[0].excludedMarkets = [42]; },
    s => { delete s.brands; },
    s => { s.changes = Array.from({ length: 51 }, (_, i) => ({ ...s.changes[0], id: i + 1 })); },
  ]) {
    const raw = sample();
    mutate(raw.schema);
    assert.equal(projectSettingsRead(raw, scope), null, String(mutate));
  }
});

test('a choice key is scoped to a field, a non-brand route can lack a brand, and empty lists are valid', () => {
  const raw = sample();
  raw.schema.choices.push({ ...raw.schema.choices[0], field: 'product' });
  Object.assign(raw.schema.sources[0], { brand: null, sender: 'arrived', pipelineKey: '' });
  assert.deepEqual(projectSettingsRead(raw, scope), raw);
  for (const key in raw.schema) raw.schema[key] = [];
  assert.deepEqual(projectSettingsRead(raw, scope), raw);
});

test('only a complete bounded JSON success can reach Settings', async () => {
  const signal = new AbortController().signal;
  assert.deepEqual(await readSettingsBody(Response.json(sample()), signal, scope), sample());
  for (const r of [
    Response.json(sample(), { status: 403 }), Response.json(sample(), { status: 503 }),
    new Response(JSON.stringify(sample())), Response.json({ ...sample(), extra: 'x'.repeat(262144) }),
    Response.json(sample(), { headers: { 'content-length': '42' } }),
    new Response('{', { headers: { 'content-type': 'application/json' } }),
  ]) assert.equal(await readSettingsBody(r, signal, scope), null);
  assert.equal(await readSettingsBody(Response.json(sample()), AbortSignal.abort(), scope), null);
});

test('candidate stays outside the reviewed list until independent admission', () => {
  const operations = readFileSync(new URL('../../app/_lib/gateway/reviewed-operations.ts', import.meta.url), 'utf8');
  assert.doesNotMatch(operations, /sales\/schema|settings-read-projection/);
});
