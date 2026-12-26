/**
 * Response policy for the Sales table read (search and table columns). NOT mounted in a
 * Next route and NOT in any reviewed operation list: written for the independent review
 *. Admission (the operation, its schema, digest and mount)
 * belongs to the reviewer; the author pins nothing.
 *
 * Django (`cmdop_crm/crm/apps/sales/api.py`, `DealTableView`) stays the only JWT, project, Sales grant and scope authority.
 * This module bounds what may reach the browser: an exact query (each parameter once, in its reviewed shape), JSON, a
 * byte cap and a deadline, the listed fields rebuilt one by one (nothing unlisted is copied), a page no longer than it
 * asked for and a cursor that names its own last row, and generic refusals. A surprising shape is unavailable.
 */
import { boundedJson } from './scoped-json-read.mjs';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const PATH = /^\/api\/apix\/crm\/tenants\/([^/]+)\/projects\/([^/]+)\/sales\/deals\/$/;
const KEY = /^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$/;
const BEARER = /^Bearer [^\s,]+$/i;
const FIELD_CONTROLS = /[\u0000-\u001f\u007f]/;
const TEXT_CONTROLS = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const OUT = Object.freeze({ 'Cache-Control': 'private, no-store', Vary: 'Authorization, Accept' });
/** Django's DEAL_TABLE_LIMIT, DEAL_SEARCH_MAX and TABLE_TEXT; a longer page, search or cell is not what was reviewed. */
export const SALES_TABLE_LIMITS = Object.freeze({ rows: 50, search: 100, cell: 500, bytes: 131072 });
export const SALES_TABLE_TIMEOUT_MS = 3000;

const object = x => x !== null && typeof x === 'object' && !Array.isArray(x);
const list = (x, max) => Array.isArray(x) && x.length <= max;
const text = (x, max, { blank = false, multiline = false } = {}) => typeof x === 'string' &&
  [...x].length <= max && (blank || x.trim().length > 0) && !(multiline ? TEXT_CONTROLS : FIELD_CONTROLS).test(x);
const day = x => {
  if (typeof x !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(x)) return false;
  const [y, m, d] = x.split('-').map(Number);
  const actual = new Date(Date.UTC(y, m - 1, d));
  return y >= 1000 && actual.getUTCFullYear() === y && actual.getUTCMonth() + 1 === m && actual.getUTCDate() === d;
};
const optionalDay = x => x === null || day(x);
const uuid = x => typeof x === 'string' && UUID.test(x);

/**
 * The browser's query, or null: only `pipeline` (a key), `q` (1–100 printable characters, not blank), `outcome`
 * (open or all), `limit` (1–50, written plainly) and `after` (a canonical id), each at most once.
 */
export function salesTableQuery(search) {
  const params = new URLSearchParams(search);
  const names = [...params.keys()];
  if (new Set(names).size !== names.length) return null;
  const query = { pipeline: null, q: '', outcome: 'open', limit: SALES_TABLE_LIMITS.rows, after: null };
  for (const [name, value] of params) {
    if (name === 'pipeline' && KEY.test(value)) query.pipeline = value;
    else if (name === 'q' && text(value, SALES_TABLE_LIMITS.search)) query.q = value;
    else if (name === 'outcome' && (value === 'open' || value === 'all')) query.outcome = value;
    else if (name === 'limit' && /^[1-9]\d?$/.test(value) && Number(value) <= SALES_TABLE_LIMITS.rows) query.limit = Number(value);
    else if (name === 'after' && uuid(value)) query.after = value;
    else return null;
  }
  return query;
}

function row(d) {
  const p = d?.closeProbability;
  if (!object(d) || !uuid(d.id) || !text(d.name, 255) || typeof d.stage !== 'string' || !KEY.test(d.stage) ||
      !text(d.budgetBand, 64, { blank: true }) || !(p === null || (Number.isSafeInteger(p) && p >= 0 && p <= 100)) ||
      !text(d.probabilityReason, SALES_TABLE_LIMITS.cell, { blank: true, multiline: true }) ||
      !optionalDay(d.nextFollowUpOn) || !optionalDay(d.closingOn) || !optionalDay(d.onHoldUntil) ||
      !text(d.area, 64, { blank: true }) || !list(d.product, 32) || d.product.some(s => !text(s, 255, { blank: true })) ||
      !text(d.nextStep, SALES_TABLE_LIMITS.cell, { blank: true, multiline: true }) ||
      !Number.isSafeInteger(d.version) || d.version < 1) return null;
  return { id: d.id, name: d.name, stage: d.stage, budgetBand: d.budgetBand, closeProbability: p,
    probabilityReason: d.probabilityReason, nextFollowUpOn: d.nextFollowUpOn, closingOn: d.closingOn,
    onHoldUntil: d.onHoldUntil, area: d.area, product: [...d.product], nextStep: d.nextStep, version: d.version };
}

/** Rebuild one page from its listed fields, or null. `query` is what `salesTableQuery` accepted for this request. */
export function projectSalesTable(raw, query) {
  if (!object(raw) || !object(query) || !Number.isSafeInteger(raw.total) || raw.total < 0 ||
      !list(raw.deals, query.limit) || raw.total < raw.deals.length ||
      !(raw.nextCursor === null || uuid(raw.nextCursor))) return null;
  if (raw.pipeline === '') {
    // A project without pipelines has nothing to list, and cannot have been asked for one.
    return query.pipeline === null && raw.total === 0 && raw.deals.length === 0 && raw.nextCursor === null
      ? { pipeline: '', total: 0, deals: [], nextCursor: null } : null;
  }
  if (typeof raw.pipeline !== 'string' || !KEY.test(raw.pipeline) ||
      (query.pipeline !== null && raw.pipeline !== query.pipeline)) return null;
  const deals = [];
  for (const d of raw.deals) {
    const next = row(d);
    if (!next) return null;
    deals.push(next);
  }
  if (new Set(deals.map(d => d.id)).size !== deals.length) return null;
  // Django sends a cursor only for a full page, and it names that page's last row.
  if (raw.nextCursor !== null && (deals.length !== query.limit || raw.nextCursor !== deals.at(-1).id)) return null;
  if (raw.nextCursor === null && query.after === null && raw.total !== deals.length) return null;
  return { pipeline: raw.pipeline, total: raw.total, deals, nextCursor: raw.nextCursor };
}

const json = (payload, status, extra = {}) => Response.json(payload, { status, headers: { ...OUT, ...extra } });
const deny = () => json({ detail: 'Not found.' }, 404);
const guest = () => json({ detail: 'Authentication required.' }, 401, { 'WWW-Authenticate': 'Bearer' });
const unavailable = () => json({ detail: 'Sales unavailable.' }, 503);
const discard = body => { void body?.cancel?.().catch(() => undefined); };

/** Synthetic callback injection in tests; an admitted mount must pass its ONLY strict, pinned GET. */
export function createSalesTableBoundary(handler, options = {}) {
  if (typeof handler?.GET !== 'function') throw new TypeError('Strict reviewed GET handler required');
  const { tenantId, responseTimeoutMs = SALES_TABLE_TIMEOUT_MS, maxBytes = SALES_TABLE_LIMITS.bytes } = options;
  if (!uuid(tenantId)) throw new TypeError('A canonical tenant is required');
  if (!Number.isSafeInteger(responseTimeoutMs) || responseTimeoutMs < 1 || responseTimeoutMs > 5000 ||
      !Number.isSafeInteger(maxBytes) || maxBytes < 256 || maxBytes > SALES_TABLE_LIMITS.bytes) {
    throw new TypeError('Response bounds cannot grow');
  }
  return Object.freeze({ async GET(request) {
    let url;
    try { url = new URL(request.url); } catch { return deny(); }
    if (request.method !== 'GET' || url.hash || url.username || url.password) return deny();
    const found = PATH.exec(url.pathname);
    if (!found || found[1] !== tenantId || !uuid(found[2])) return deny();
    const query = salesTableQuery(url.search);
    if (!query) return json({ detail: 'Unexpected query parameter.' }, 400);
    const bearer = request.headers.get('Authorization');
    if (!bearer || !BEARER.test(bearer)) return guest();
    let upstream;
    try { upstream = await handler.GET(request); } catch { return unavailable(); }
    if (upstream.status !== 200) discard(upstream.body);
    if (upstream.status === 401) return guest();
    if (upstream.status === 403) return json({ detail: 'Sales unavailable.' }, 403);
    if (upstream.status === 406) return json({ detail: 'JSON response required.' }, 406);
    if (upstream.status !== 200) return unavailable();
    const raw = await boundedJson(upstream, request.signal, maxBytes, responseTimeoutMs);
    const projected = projectSalesTable(raw, query);
    return projected ? json(projected, 200) : unavailable();
  } });
}
