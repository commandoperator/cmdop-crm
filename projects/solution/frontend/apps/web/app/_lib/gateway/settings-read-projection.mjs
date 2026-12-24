/**
 * Not served yet. No route or manifest entry. The proposed Django response
 * wraps SchemaSerializer in the authenticated tenant/project/viewer scope.
 * Only a strict GET can supply this response. Django still owns authorization.
 */
import { z } from 'zod';
import { boundedJson } from './scoped-json-read.mjs';

const uuid = z.string().regex(/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/);
const line = max => z.string().min(1).max(max).regex(/^[^\u0000-\u001f\u007f]+$/).refine(s => !!s.trim());
const scope = z.object({ tenantId: uuid, projectId: uuid, viewerId: line(128) });
const key = z.string().regex(/^[-a-zA-Z0-9_]{1,64}$/);
const name = line(120);
const flag = z.boolean();
const weight = z.int().min(0).max(100);
const outcome = z.enum(['open', 'won', 'lost']);
const sender = z.enum(['brand', 'arrived', 'per_lead']);
const replies = z.enum(['draft', 'none', 'timeline']);
const position = z.int().min(0).max(32767);
const unique = (item, max, id = row => row.key) =>
  z.array(item).max(max).refine(rows => new Set(rows.map(id)).size === rows.length);

const stage = z.object({ key, name, outcome, weight, ownerOnly: flag, archived: flag, deals: z.int().nonnegative() });
const pipeline = z.object({ key, name, stages: unique(stage, 128) });
const choice = z.object({
  field: z.enum(['budget_band', 'area', 'product']), key: line(64), label: name, enabled: flag,
});
// A brand has no authenticated route binding here. Only a separate routing_read check may reveal
// a sender address. Neither the current nor historical reply instructions belong to this read.
const brand = z.object({ key, name });
const source = z.object({
  key, name: line(160), brand: key.nullable(), sender, replies, enabled: flag, autopilot: flag,
  pipelineKey: z.union([key, z.literal('')]), excludedMarkets: z.array(line(120)).max(128),
});

// Rebuild [before, after] pairs per subject. Never pass through the engine's JSONField.
// A change affecting only hidden fields keeps its date and subject with an empty diff.
const pair = value => z.tuple([value.nullable(), value]).optional();
const change = (subject, fields) => z.object({
  id: z.int().positive(), at: z.iso.datetime({ offset: true }), subject: z.literal(subject),
  key: line(129), by: z.enum(['configuration', 'person', 'service']),
  // _who can fall back to an account's email. Do not send that address to the browser.
  who: line(254).transform(value => value.includes('@') ? 'Team member' : value),
  created: flag, undone: flag, changes: z.object(fields),
});
const history = z.discriminatedUnion('subject', [
  change('stage', { name: pair(name), weight: pair(weight), owner_only: pair(flag), archived: pair(flag),
    outcome: pair(outcome) }),
  change('pipeline', { name: pair(name), order: pair(z.array(key).max(128)) }),
  change('choice', { label: pair(name), enabled: pair(flag), position: pair(position) }),
  change('brand', { name: pair(name) }),
  change('source', { name: pair(line(160)), sender: pair(sender), replies: pair(replies),
    autopilot: pair(flag), enabled: pair(flag), position: pair(position) }),
]);

const response = scope.extend({
  schema: z.object({
    pipelines: unique(pipeline, 64),
    choices: unique(choice, 1000, row => row.field + '/' + row.key),
    brands: unique(brand, 128),
    sources: unique(source, 256),
    changes: unique(history, 50, row => row.id),
  }),
});

export function projectSettingsRead(raw, expected) {
  const target = scope.safeParse(expected);
  if (!target.success || raw?.tenantId !== target.data.tenantId || raw.projectId !== target.data.projectId ||
      raw.viewerId !== target.data.viewerId) return null;
  const parsed = response.safeParse(raw);
  if (!parsed.success) return null;
  const { brands, sources } = parsed.data.schema;
  const known = new Set(brands.map(item => item.key));
  for (const item of sources) {
    if (item.brand !== null && !known.has(item.brand)) return null;
    if (item.replies === 'draft' && item.sender === 'brand' && !item.brand) return null;
    if (item.autopilot && (!item.enabled || item.replies !== 'draft')) return null;
  }
  return parsed.data;
}

export async function readSettingsBody(upstream, signal, expected) {
  if (upstream.status !== 200 || signal.aborted) {
    void upstream.body?.cancel().catch(() => undefined);
    return null;
  }
  const data = await boundedJson(upstream, signal, 262144, 3000);
  return signal.aborted ? null : projectSettingsRead(data, expected);
}
