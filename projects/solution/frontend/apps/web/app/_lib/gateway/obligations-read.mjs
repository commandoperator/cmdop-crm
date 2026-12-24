// Mounted workspace GET. Django checks current grants. This projector bounds the
// two mail pages together and exposes only the fields used by the desk.
import { isDeploymentProfile } from '../deployment-profile.mjs';
import { boundedJson } from './scoped-json-read.mjs';

export const OBLIGATIONS_MAX_BYTES = 262144;
export const OBLIGATIONS_MAX_ITEMS = Object.freeze({ mail: 200, deals: 200, tasks: 0 });
export const OBLIGATIONS_READ_TIMEOUT_MS = 3000;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const CANONICAL_PATH = /^\/api\/apix\/crm\/tenants\/([0-9a-f-]{36})\/projects\/([0-9a-f-]{36})\/workspace\/obligations\/$/;
const BEARER = /^Bearer [^\s,]+$/i;
const VERSION = /^(?:0|[1-9][0-9]{0,19})$/;
const CONTROL = /[\u0000-\u001f\u007f]/;
const HEADERS = Object.freeze({ 'Cache-Control': 'private, no-store', Vary: 'Authorization, Accept' });
const KINDS = Object.freeze({ mail: ['reply', 'waiting'], deals: ['followup'], tasks: ['promised', 'waiting'] });
// Django reads up to 200 reply sources and an independent page of 200 polled conversations.
const THREAD_PAGE_SIZE = 200;
const COVERAGE = Object.freeze({ mail: ['complete','incomplete','unavailable'], deals: ['complete','unavailable'], tasks: ['unavailable'] });
const REFUSED = Object.freeze({ detail: 'Obligations unavailable.' });

const plain = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const equal = (a,b) => JSON.stringify(a) === JSON.stringify(b);
const text = (value, limit, nonblank=true) => typeof value === 'string' && [...value].length <= limit &&
  !CONTROL.test(value) && (!nonblank || value.trim().length > 0);

// Canonical Gregorian day: refuse dates such as 2026-02-30, not just regex shape.
function validDay(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const [y,m,d] = value.split('-').map(Number);
  if (y < 1000 || y > 9999 || m < 1 || m > 12 || d < 1 || d > 31) return false;
  const actual = new Date(Date.UTC(y,m-1,d));
  return actual.getUTCFullYear() === y && actual.getUTCMonth()+1 === m && actual.getUTCDate() === d;
}
const optionalName = (value, id) => (id === null && value === null) || (id !== null && text(value, 255));
const optionalUuid = value => value === null || (typeof value === 'string' && UUID.test(value));

/**
 * Return only stable CRM obligations facts; unknown backend fields are dropped.
 * Any impossible source/coverage/kind, item duplication or malformed fact
 * refuses the WHOLE response. Never turn unknown data into a known zero.
 */
export function projectObligations(source) {
  if (!plain(source) || !validDay(source.today) || !Array.isArray(source.sources) ||
      !Array.isArray(source.items) || source.sources.length !== 3 || source.items.length > 400 + THREAD_PAGE_SIZE) return null;
  const seenSources = new Set();
  const sources = [];
  for (let i=0;i<source.sources.length;i++) {
    const row = source.sources[i];
    const id = ['mail','deals','tasks'][i];
    if (!plain(row) || row.id !== id || seenSources.has(id) ||
        !Array.isArray(row.kinds) || !equal(row.kinds, KINDS[id]) ||
        !COVERAGE[id].includes(row.coverage) || typeof row.truncated !== 'boolean' ||
        (row.coverage === 'unavailable' && row.truncated)) return null;
    sources.push({ id, kinds: [...KINDS[id]], coverage: row.coverage, truncated: row.truncated });
    seenSources.add(id);
  }
  // Backend refuses a project if all real sources are unavailable, not zero.
  if (sources[0].coverage === 'unavailable' && sources[1].coverage === 'unavailable') return null;

  const ids = new Set();
  const counts = { mail:0, deals:0, tasks:0 };
  const items = [];
  const threads = new Set();
  for (const row of source.items) {
    if (!plain(row) || !['mail','deals'].includes(row.sourceId) || !UUID.test(row.id?.slice?.(row.sourceId.length+1) ?? '') ||
        row.id !== `${row.sourceId}:${row.id.slice(row.sourceId.length+1)}` || ids.has(row.id) ||
        !KINDS[row.sourceId].includes(row.kind) ||
        !optionalUuid(row.contactId) || !optionalUuid(row.dealId) ||
        !optionalName(row.dealName, row.dealId) ||
        typeof row.revision !== 'string' || !VERSION.test(row.revision) ||
        BigInt(row.revision) > 18446744073709551615n ||
        !(row.dueOn === null || validDay(row.dueOn))) return null;
    if (row.sourceId === 'mail') {
      if (row.dealId !== null || row.dealName !== null) return null;
      if (row.kind === 'waiting' || row.dueOn !== null) {
        // Incoming summaries carry a day and sender even before a People match.
        // Outgoing summaries wait on the recipient and never link our own address.
        if (!text(row.contactName, 255) ||
            (row.kind === 'waiting' && (row.dueOn !== null || row.contactId !== null))) return null;
        threads.add(row.id);
        if (threads.size > THREAD_PAGE_SIZE) return null;
      } else if (!optionalName(row.contactName, row.contactId)) return null;
    } else if (!optionalName(row.contactName, row.contactId) || row.dealId !== row.id.slice('deals:'.length) || row.dealName === null || row.dueOn === null) return null;
    ids.add(row.id);
    counts[row.sourceId]++;
    if (counts.mail - threads.size > OBLIGATIONS_MAX_ITEMS.mail || counts.deals > OBLIGATIONS_MAX_ITEMS.deals) return null;
    if (sources[row.sourceId === 'mail' ? 0 : 1].coverage === 'unavailable') return null;
    items.push({ id:row.id, kind:row.kind, sourceId:row.sourceId, contactId:row.contactId,
      contactName:row.contactName, dealId:row.dealId, dealName:row.dealName,
      dueOn:row.dueOn, revision:row.revision });
  }
  // A short page can still be truncated. Django removes snoozed rows after
  // paging. Keep its warning, and flag any additional clipping at the Web cap.
  if (counts.mail > OBLIGATIONS_MAX_ITEMS.mail) {
    sources[0].truncated = true;
    let remaining = OBLIGATIONS_MAX_ITEMS.mail - threads.size;
    const visible = items.filter(item => item.sourceId !== 'mail' || threads.has(item.id) || remaining-- > 0);
    return { today:source.today, sources, items:visible };
  }
  return { today:source.today, sources, items };
}

const response = (value,status,extra={}) => Response.json(value,{status,headers:{...HEADERS,...extra}});
const deny = () => response({ detail:'Not found.' },404);
const missing = () => response({ detail:'Authentication required.' },401,{'WWW-Authenticate':'Bearer'});
const unavailable = () => response(REFUSED,503);
const discard = body => { void body?.cancel?.().catch(() => {}); };

// Only the reviewed Django-CFG GET handler is used by the Next route.
export function createObligationsReadBoundary(handler,options={}) {
  if (typeof handler?.GET !== 'function') throw new TypeError('Reviewed strict proxy GET required');
  const { profile, tenantId, maxResponseBytes=OBLIGATIONS_MAX_BYTES,
    responseTimeoutMs=OBLIGATIONS_READ_TIMEOUT_MS }=options;
  if (!isDeploymentProfile(profile) || !UUID.test(tenantId ?? '')) throw new TypeError('Configured tenant and profile required');
  if (!Number.isSafeInteger(maxResponseBytes) || maxResponseBytes < 1024 || maxResponseBytes > OBLIGATIONS_MAX_BYTES ||
      !Number.isSafeInteger(responseTimeoutMs) || responseTimeoutMs < 1 || responseTimeoutMs > 5000)
    throw new TypeError('Obligations response bounds invalid');
  return Object.freeze({ async GET(request) {
    let url;
    try { url = new URL(request.url); } catch { return deny(); }
    if (request.method !== 'GET' || url.search || url.hash || url.username || url.password) return deny();
    const found = CANONICAL_PATH.exec(url.pathname);
    if (!found || !UUID.test(found[1]) || !UUID.test(found[2]) || found[1] !== tenantId) return deny();
    const bearer = request.headers.get('Authorization');
    if (!bearer || !BEARER.test(bearer)) return missing();
    let upstream;
    try { upstream = await handler.GET(request); } catch { return unavailable(); }
    if (upstream.status !== 200) discard(upstream.body);
    if (upstream.status === 401) return missing();
    if (upstream.status === 403) return response({ detail:'Obligations unavailable.' },403);
    if (upstream.status === 406) return response({ detail:'JSON response required.' },406);
    if (upstream.status !== 200) return unavailable();
    const input = await boundedJson(upstream,request.signal,maxResponseBytes,responseTimeoutMs);
    const output = projectObligations(input);
    return output ? response(output,200) : unavailable();
  } });
}
