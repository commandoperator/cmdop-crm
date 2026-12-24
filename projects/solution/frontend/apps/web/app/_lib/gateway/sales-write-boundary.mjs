/**
 * A candidate: a bounded, source-qualified write envelope around an
 * injected Django-CFG strict-v3 handler. Never mounted in the existing Next
 * route, which continues to export POST=deny and PUT=deny.
 *
 * This is NOT a JWT/Origin authority: check the exact browser Origin here;
 * forward the existing bearer to Django, which rechecks actor, tenant, grant,
 * record version and idempotency inside a PostgreSQL transaction.
 * No automatic retry, fallback, additional operation or implicit final stage.
 */
import { isDeploymentProfile } from '../deployment-profile.mjs';
import { LeadState } from '../api/generated/models/leadState.zod.ts';
import { DealState } from '../api/generated/models/dealState.zod.ts';
import { projectSalesWriteBody } from './sales-write-contract.mjs';
import { boundedJson } from './scoped-json-read.mjs';

const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
const PATH = new RegExp(
  '^/api/apix/crm/tenants/(' + UUID + ')/projects/(' + UUID +
  ')/sales/(?:leads/(' + UUID + ')/(status|convert)|deals/(' + UUID +
  ')/(stage|follow-up|stage-changes/([1-9][0-9]*)/undo))/?$',
);
const BEARER = /^Bearer [^\s,]{1,4096}$/i;
// Accept must name the actual JSON media type, not application/json-evil.
export const JSON_ACCEPT = /(?:^|,)\s*application\/json(?:\s*;\s*q=1(?:\.0{1,3})?)?\s*(?=,|$)/i;
const RESPONSE_HEADERS = Object.freeze({
  'Cache-Control': 'private, no-store', Vary: 'Authorization, Origin, Accept',
});
const REQUEST_BYTES = 12288;
const RESPONSE_BYTES = 4096;
const TIMEOUT_MS = 3000;
const CONTROL = /[\u0000-\u001f\u007f]/;
const plain = x => x !== null && typeof x === 'object' && !Array.isArray(x) &&
  [Object.prototype, null].includes(Object.getPrototypeOf(x));
const reply = (status, detail, extra = {}) =>
  Response.json({ detail }, { status, headers: { ...RESPONSE_HEADERS, ...extra } });
const deny = () => reply(404, 'Not found.');
const guest = () => reply(401, 'Authentication required.', { 'WWW-Authenticate': 'Bearer' });
const unavailable = () => reply(503, 'Sales service unavailable.');
const discard = body => { void body?.cancel?.().catch(() => undefined); };

export function exactPublicOrigin(value) {
  if (typeof value !== 'string') return false;
  try {
    const parsed = new URL(value);
    return ['http:', 'https:'].includes(parsed.protocol) && parsed.origin === value &&
      !parsed.username && !parsed.password && parsed.pathname === '/' && !parsed.search && !parsed.hash;
  } catch { return false; }
}

function readWithAbort(reader, signal) {
  if (signal.aborted) return Promise.reject(signal.reason ?? new Error('aborted'));
  return new Promise((resolve, reject) => {
    const abort = () => {
      void reader.cancel().catch(() => undefined);
      reject(signal.reason ?? new Error('aborted'));
    };
    signal.addEventListener('abort', abort, { once: true });
    reader.read().then(
      result => { signal.removeEventListener('abort', abort); resolve(result); },
      error => { signal.removeEventListener('abort', abort); reject(error); },
    );
  });
}

/** A canonical, byte-limited JSON body also refuses duplicate object keys. */
export async function readCanonicalBody(request, limit, timeoutMs) {
  const len = request.headers.get('content-length');
  if (len !== null && (!/^\d+$/.test(len) || Number(len) > limit)) return null;
  if (!request.body) return null;
  const deadline = new AbortController();
  const timer = setTimeout(() => deadline.abort(new Error('request deadline')), timeoutMs);
  const signal = AbortSignal.any([request.signal, deadline.signal]);
  const reader = request.body.getReader();
  const chunks = [];
  let bytes = 0;
  try {
    for (;;) {
      const { value, done } = await readWithAbort(reader, signal);
      if (done) break;
      bytes += value.byteLength;
      if (bytes > limit) return null;
      chunks.push(value);
    }
    if (bytes === 0 || (len !== null && bytes !== Number(len))) return null;
    const text = new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks, bytes));
    return { text, body: JSON.parse(text) };
  } catch { return null; }
  finally {
    clearTimeout(timer);
    if (bytes > limit || signal.aborted) void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

function targetOf(path, method) {
  const match = PATH.exec(path);
  if (!match) return null;
  const [, tenantId, projectId, leadId, leadCommand, dealId, dealCommand, changeId] = match;
  let operationId;
  if (leadId) {
    operationId = leadCommand === 'status' ? 'crm_sales_lead_status' : 'crm_sales_lead_convert';
    if (method !== 'POST') return null;
  } else if (dealCommand === 'stage') {
    operationId = 'crm_sales_deal_stage';
    if (method !== 'POST') return null;
  } else if (dealCommand === 'follow-up') {
    operationId = 'crm_sales_deal_follow_up';
    if (method !== 'PUT') return null;
  } else {
    operationId = 'crm_sales_deal_stage_undo';
    if (method !== 'POST' || !Number.isSafeInteger(Number(changeId)) ||
        Number(changeId) < 1 || Number(changeId) > 2147483647 ||
        String(Number(changeId)) !== changeId) return null;
  }
  return { tenantId, projectId, selectedId: leadId || dealId, operationId };
}

function projectSuccess(operationId, source, selectedId, previousVersion) {
  const model = operationId.startsWith('crm_sales_lead_') ? LeadState : DealState;
  const parsed = model.safeParse(source);
  if (!parsed.success) return null;
  const value = parsed.data;
  if (value.id !== selectedId || !Number.isSafeInteger(value.version) ||
      value.version !== previousVersion + 1) return null;
  if ('name' in value && (typeof value.name !== 'string' || value.name.length > 255 ||
      CONTROL.test(value.name) || value.pipeline.length > 64 || CONTROL.test(value.pipeline) ||
      value.stage.length > 64 || CONTROL.test(value.stage))) return null;
  return value;
}

/**
 * Return one UNMOUNTED boundary, with ONLY POST and PUT. Its handler must
 * already have the independently reviewed exact thirteen-operation policy.
 * The caller/test injects an official strict Django-CFG handler. This module
 * never constructs a policy, signs a visitor or dispatches another transport.
 */
export function createSourceOnlySalesWriteBoundary(handler, options = {}) {
  if (typeof handler?.POST !== 'function' || typeof handler?.PUT !== 'function')
    throw new TypeError('Exact official POST/PUT proxy required');
  const { tenantId, profile, publicOrigin,
    requestBytes = REQUEST_BYTES, responseBytes = RESPONSE_BYTES,
    timeoutMs = TIMEOUT_MS,
    // Only this operation and these statuses: a production deployment's marks on a lead.
    marks = null } = options;
  if (!new RegExp('^' + UUID + '$').test(tenantId) ||
      !isDeploymentProfile(profile) || !exactPublicOrigin(publicOrigin))
    throw new TypeError('Private exact tenant/profile/origin required');
  if (!Number.isSafeInteger(requestBytes) || requestBytes < 512 || requestBytes > REQUEST_BYTES ||
      !Number.isSafeInteger(responseBytes) || responseBytes < 512 || responseBytes > RESPONSE_BYTES ||
      !Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 5000)
    throw new TypeError('Request and response bounds cannot grow');

  async function requestWrite(request) {
    let url;
    try { url = new URL(request.url); } catch { return deny(); }
    if (url.search || url.hash || url.username || url.password) return deny();
    const target = targetOf(url.pathname, request.method);
    if (!target || target.tenantId !== tenantId) return deny();
    if (marks && target.operationId !== 'crm_sales_lead_status') return deny();
    // The browser URL may legitimately be an internal Next origin. Only the
    // configured deployment origin and exact browser Origin are accepted.
    if (request.headers.get('Origin') !== publicOrigin) return reply(403, 'Forbidden.');
    if (!JSON_ACCEPT.test(request.headers.get('Accept') ?? ''))
      return reply(406, 'JSON response required.');
    const bearer = request.headers.get('Authorization');
    if (!bearer || !BEARER.test(bearer)) return guest();
    if (request.headers.get('Content-Type') !== 'application/json')
      return reply(415, 'JSON body required.');
    const raw = await readCanonicalBody(request, requestBytes, timeoutMs);
    if (!raw || !plain(raw.body)) return reply(400, 'Invalid command.');
    const payload = projectSalesWriteBody(target.operationId, raw.body);
    if (!payload || JSON.stringify(payload) !== raw.text) return reply(400, 'Invalid command.');
    if (marks && !marks.includes(payload.status)) return reply(400, 'Invalid command.');

    // Restore the terminal slash only for these five exact reviewed shapes,
    // before the independent strict-v3 compiler; not a general URL rewrite.
    const canonicalUrl = new URL(url);
    if (!canonicalUrl.pathname.endsWith('/')) canonicalUrl.pathname += '/';
    const canonical = new Request(canonicalUrl, {
      method: request.method,
      headers: request.headers,
      body: JSON.stringify(payload),
      signal: request.signal,
    });
    let upstream;
    try { upstream = await handler[request.method](canonical); }
    catch { return unavailable(); } // The effect may have committed; NEVER retry.
    if (upstream.status !== 200) discard(upstream.body);
    if (upstream.status === 400) return reply(400, 'Invalid command.');
    if (upstream.status === 401) return guest();
    if (upstream.status === 403) return reply(403, 'Sales unavailable.');
    if (upstream.status === 409) return reply(409, 'Record changed; refresh before editing.');
    if (upstream.status !== 200) return unavailable();
    const response = await boundedJson(upstream, request.signal, responseBytes, timeoutMs);
    const projected = projectSuccess(target.operationId, response, target.selectedId, payload.expectedVersion);
    return projected
      ? Response.json(projected, { status: 200, headers: RESPONSE_HEADERS })
      : unavailable();
  }

  return Object.freeze({
    POST: requestWrite,
    PUT: requestWrite,
  });
}
