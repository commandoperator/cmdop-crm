/**
 * Response policy for Realty's two deal room reads. NOT mounted in a Next route and NOT in any
 * reviewed operation list: written for an independent review.
 * Admission (the operations, their digest and the mount) belongs to the reviewer; the author pins nothing.
 *
 * Django (`consumers/realty/api.py`) stays the only JWT, project, Sales grant and scope authority. This module only
 * bounds what may reach the browser: JSON, a byte cap and a deadline, the listed fields rebuilt one by one (nothing
 * unlisted is copied), and generic refusals. A surprising shape is unavailable, never half a page.
 * Realty profile only; no query string (the page filters by pipeline in the browser).
 */
import { boundedJson } from './scoped-json-read.mjs';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const PATH = /^\/api\/apix\/crm\/tenants\/([^/]+)\/projects\/([^/]+)\/ext\/realty\/deal-room\/(?:([^/]+)\/)?$/;
const KEY = /^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$/;
const BEARER = /^Bearer [^\s,]+$/i;
const DATETIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const FIELD_CONTROLS = /[\u0000-\u001f\u007f]/;
const TEXT_CONTROLS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const OUT = Object.freeze({ 'Cache-Control': 'private, no-store', Vary: 'Authorization, Accept' });
const LIMITS = Object.freeze({ room: 98304, opportunity: 32768 });
export const REALTY_READ_LIMITS = LIMITS;
export const REALTY_READ_TIMEOUT_MS = 3000;
/** Django's ROOM_LIMIT; a longer list is not what was reviewed. */
const ROOM_ROWS = 200;
/** Stage names are up to 120 characters in Django (`Stage.name`), keys up to 64. */
const STAGE = 120;

const object = x => x !== null && typeof x === 'object' && !Array.isArray(x);
const list = (x, max) => Array.isArray(x) && x.length <= max;
const text = (x, max, { blank = false, multiline = false } = {}) => typeof x === 'string' &&
  [...x].length <= max && (blank || x.trim().length > 0) && !(multiline ? TEXT_CONTROLS : FIELD_CONTROLS).test(x);
const count = x => Number.isSafeInteger(x) && x >= 0;
const day = x => {
  if (typeof x !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(x)) return false;
  const [y, m, d] = x.split('-').map(Number);
  const actual = new Date(Date.UTC(y, m - 1, d));
  return y >= 1000 && actual.getUTCFullYear() === y && actual.getUTCMonth() + 1 === m && actual.getUTCDate() === d;
};
const optionalDay = x => x === null || day(x);
const uuid = x => typeof x === 'string' && UUID.test(x);
const unique = (items, id) => new Set(items.map(id)).size === items.length;

function likelihood(x) {
  if (x === null) return { ok: true, value: null };
  if (!object(x) || !Number.isSafeInteger(x.percent) || x.percent < 0 || x.percent > 100 ||
      !['probability', 'stage'].includes(x.source)) return { ok: false };
  return { ok: true, value: { percent: x.percent, source: x.source } };
}

function named(items, max) {
  if (!list(items, max)) return null;
  const out = [];
  for (const p of items) {
    if (!object(p) || typeof p.key !== 'string' || !KEY.test(p.key) || !text(p.name, 255)) return null;
    out.push({ key: p.key, name: p.name });
  }
  return unique(out, p => p.key) ? out : null;
}

function projectRoom(raw) {
  const pipelines = named(raw.pipelines, 32);
  if (!pipelines || !(raw.pipeline === null || (typeof raw.pipeline === 'string' && KEY.test(raw.pipeline))) ||
      !list(raw.rows, ROOM_ROWS) || !list(raw.band, 64) || !count(raw.total) || typeof raw.truncated !== 'boolean' ||
      raw.total < raw.rows.length || raw.truncated !== raw.total > raw.rows.length) return null;
  const rows = [];
  for (const r of raw.rows) {
    if (!object(r) || !uuid(r.id) || !text(r.name, 255) || !list(r.people, 50) ||
        r.people.some(n => !text(n, 255, { blank: true })) || typeof r.pipelineKey !== 'string' || !KEY.test(r.pipelineKey) ||
        !text(r.pipeline, 255) || !text(r.stage, STAGE) || !optionalDay(r.nextFollowUpOn) ||
        !optionalDay(r.closingOn) || typeof r.overdue !== 'boolean') return null;
    const l = likelihood(r.likelihood);
    if (!l.ok) return null;
    rows.push({ id: r.id, name: r.name, people: [...r.people], pipelineKey: r.pipelineKey, pipeline: r.pipeline,
      stage: r.stage, likelihood: l.value, nextFollowUpOn: r.nextFollowUpOn, closingOn: r.closingOn, overdue: r.overdue });
  }
  if (!unique(rows, r => r.id)) return null;
  const band = [];
  for (const b of raw.band) {
    if (!object(b) || typeof b.key !== 'string' || !KEY.test(b.key) || !text(b.label, 255) || !count(b.count)) return null;
    band.push({ key: b.key, label: b.label, count: b.count });
  }
  if (!unique(band, b => b.key)) return null;
  return { pipelines, pipeline: raw.pipeline, rows, band, total: raw.total, truncated: raw.truncated };
}

function projectOpportunity(raw, selectedId) {
  if (raw.id !== selectedId || !text(raw.name, 255) || !text(raw.pipeline, 255) || !text(raw.current, STAGE) ||
      !['open', 'won', 'lost'].includes(raw.outcome) || !text(raw.likelihoodReason, 2000, { blank: true, multiline: true }) ||
      !text(raw.budgetBand, 255, { blank: true }) || !text(raw.area, 255, { blank: true }) ||
      !list(raw.product, 32) || raw.product.some(s => !text(s, 255, { blank: true })) ||
      !list(raw.milestones, 16) || !list(raw.people, 100) || !list(raw.timeline, 100) ||
      !text(raw.nextStep, 10000, { blank: true, multiline: true }) ||
      !text(raw.evidence, 10000, { blank: true, multiline: true }) ||
      !Number.isSafeInteger(raw.version) || raw.version < 1) return null;
  const path = named(raw.path, 32);
  const l = likelihood(raw.likelihood);
  if (!path || !l.ok) return null;
  const milestones = [];
  for (const m of raw.milestones) {
    if (!object(m) || typeof m.key !== 'string' || !KEY.test(m.key) || !text(m.label, 255) || !day(m.on) ||
        !['done', 'next', 'later', 'missed'].includes(m.state)) return null;
    milestones.push({ key: m.key, label: m.label, on: m.on, state: m.state });
  }
  const people = [];
  for (const p of raw.people) {
    if (!object(p) || !uuid(p.contactId) || !text(p.name, 255, { blank: true }) || !text(p.role, 64) || !list(p.others, 50)) return null;
    const others = [];
    for (const o of p.others) {
      if (!object(o) || !uuid(o.id) || o.id === selectedId || !text(o.name, 255) || !text(o.stage, STAGE)) return null;
      others.push({ id: o.id, name: o.name, stage: o.stage });
    }
    if (!unique(others, o => o.id)) return null;
    people.push({ contactId: p.contactId, name: p.name, role: p.role, others });
  }
  if (!unique(people, p => `${p.contactId}:${p.role}`)) return null;
  const timeline = [];
  for (const t of raw.timeline) {
    if (!object(t) || !Number.isSafeInteger(t.id) || t.id < 1 || !(t.fromStage === null || text(t.fromStage, STAGE)) ||
        !text(t.toStage, STAGE) || !text(t.evidence, 10000, { blank: true, multiline: true }) ||
        typeof t.at !== 'string' || !DATETIME.test(t.at) || Number.isNaN(Date.parse(t.at))) return null;
    timeline.push({ id: t.id, fromStage: t.fromStage, toStage: t.toStage, evidence: t.evidence, at: t.at });
  }
  if (!unique(timeline, t => t.id)) return null;
  return { id: raw.id, name: raw.name, pipeline: raw.pipeline, path, current: raw.current, outcome: raw.outcome,
    likelihood: l.value, likelihoodReason: raw.likelihoodReason, budgetBand: raw.budgetBand, area: raw.area,
    product: [...raw.product], milestones, people, nextStep: raw.nextStep, evidence: raw.evidence, timeline,
    version: raw.version };
}

/** Rebuild one answer from its listed fields, or null. `selectedId` is the opportunity asked for. */
export function projectRealtyRead(kind, raw, selectedId = null) {
  if (!object(raw)) return null;
  if (kind === 'room') return projectRoom(raw);
  if (kind === 'opportunity' && uuid(selectedId)) return projectOpportunity(raw, selectedId);
  return null;
}

const json = (payload, status, extra = {}) => Response.json(payload, { status, headers: { ...OUT, ...extra } });
const deny = () => json({ detail: 'Not found.' }, 404);
const guest = () => json({ detail: 'Authentication required.' }, 401, { 'WWW-Authenticate': 'Bearer' });
const unavailable = () => json({ detail: 'Deal room unavailable.' }, 503);
const discard = body => { void body?.cancel?.().catch(() => undefined); };

/** Synthetic callback injection in tests; an admitted mount must pass its ONLY strict, pinned GET. */
export function createRealtyReadBoundary(handler, options = {}) {
  if (typeof handler?.GET !== 'function') throw new TypeError('Strict reviewed GET handler required');
  const { profile, tenantId, responseTimeoutMs = REALTY_READ_TIMEOUT_MS, limits = LIMITS } = options;
  if (profile !== 'realty' || !uuid(tenantId)) throw new TypeError('The Realty profile and a canonical tenant are required');
  if (!Number.isSafeInteger(responseTimeoutMs) || responseTimeoutMs < 1 || responseTimeoutMs > 5000 ||
      !object(limits) || Object.keys(LIMITS).some(k => !Number.isSafeInteger(limits[k]) ||
        limits[k] < 256 || limits[k] > LIMITS[k])) throw new TypeError('Response bounds cannot grow');
  return Object.freeze({ async GET(request) {
    let url;
    try { url = new URL(request.url); } catch { return deny(); }
    if (request.method !== 'GET' || url.search || url.hash || url.username || url.password) return deny();
    const found = PATH.exec(url.pathname);
    if (!found) return deny();
    const [, requestedTenant, projectId, dealId] = found;
    if (requestedTenant !== tenantId || !uuid(projectId) || (dealId !== undefined && !uuid(dealId))) return deny();
    const kind = dealId === undefined ? 'room' : 'opportunity';
    const bearer = request.headers.get('Authorization');
    if (!bearer || !BEARER.test(bearer)) return guest();
    let upstream;
    try { upstream = await handler.GET(request); } catch { return unavailable(); }
    if (upstream.status !== 200) discard(upstream.body);
    if (upstream.status === 401) return guest();
    if (upstream.status === 403) return json({ detail: 'Deal room unavailable.' }, 403);
    if (upstream.status === 406) return json({ detail: 'JSON response required.' }, 406);
    if (upstream.status !== 200) return unavailable();
    const raw = await boundedJson(upstream, request.signal, limits[kind], responseTimeoutMs);
    const projected = projectRealtyRead(kind, raw, dealId ?? null);
    return projected ? json(projected, 200) : unavailable();
  } });
}
