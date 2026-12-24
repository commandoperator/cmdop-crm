/**
 * The gateway for reads under a deployment's own Django routes (`…/ext/<profile id>/…`), declared by its profile
 * (`DeploymentProfile.reads`). Django stays the only authority on the JWT, project, grant and scope.
 *
 * Two independent gates: the framework's strict proxy compiles the declared operations against the digest their
 * reviewer pinned, so a changed list answers nothing; and this module refuses a list that reaches outside the
 * profile's own prefix. It then bounds the answer (JSON, size, time) and passes only what the profile's `project`
 * rebuilt. A surprising shape is unavailable, never half a page.
 */
import { boundedJson } from './scoped-json-read.mjs';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const PROFILE = /^[a-z][a-z0-9-]{1,31}$/;
const BEARER = /^Bearer [^\s,]+$/i;
/** After the prefix: one to four segments, each a slug or one `{name}` that takes a UUID. */
const TAIL = /^(?:(?:[a-z0-9][a-z0-9-]{0,63}|\{[a-z][a-z0-9_]{0,31}\})\/){1,4}$/;
const HEADERS = Object.freeze({ 'Cache-Control': 'private, no-store', Vary: 'Authorization, Accept' });
export const CONSUMER_READ_MAX_BYTES = 131072;
export const CONSUMER_READ_TIMEOUT_MS = 3000;

const EXT = /^\/api\/apix\/crm\/tenants\/[^/]+\/projects\/[^/]+\/ext\//;
export const isConsumerReadPath = pathname => EXT.test(pathname);

const json = (body, status, extra = {}) => Response.json(body, { status, headers: { ...HEADERS, ...extra } });
const deny = () => json({ detail: 'Not found.' }, 404);
const guest = () => json({ detail: 'Authentication required.' }, 401, { 'WWW-Authenticate': 'Bearer' });
const unavailable = () => json({ detail: 'Section unavailable.' }, 503);

/** The declared operations as matchers, or a TypeError: a bad declaration must never be served in part. */
function compile(profile, reads) {
  if (!reads || typeof reads.project !== 'function' || !Array.isArray(reads.operations) ||
      reads.operations.length < 1 || reads.operations.length > 16) throw new TypeError('Declared consumer reads required');
  const prefix = `/apix/crm/tenants/{tenant_id}/projects/{project_id}/ext/${profile}/`;
  const ids = new Set();
  const shapes = new Set();
  return reads.operations.map(operation => {
    const { operationId, method, path, pathParameters, query } = operation;
    const tail = typeof path === 'string' && path.startsWith(prefix) ? path.slice(prefix.length) : '';
    const maxBytes = reads.maxBytes?.[operationId];
    const names = [...tail.matchAll(/\{([^}]+)\}/g)].map(match => match[1]);
    const expected = ['tenant_id', 'project_id', ...names].sort();
    const shape = tail.replace(/\{[^}]+\}/g, '{}');
    if (method !== 'GET' || !TAIL.test(tail) || typeof operationId !== 'string' || ids.has(operationId) ||
        shapes.has(shape) || new Set(expected).size !== expected.length ||
        !query || Object.keys(query).length || !pathParameters ||
        JSON.stringify(Object.keys(pathParameters).sort()) !== JSON.stringify(expected) ||
        Object.values(pathParameters).some(rule => rule?.type !== 'string' || rule?.format !== 'uuid') ||
        !Number.isSafeInteger(maxBytes) || maxBytes < 256 || maxBytes > CONSUMER_READ_MAX_BYTES)
      throw new TypeError('Consumer read outside its own prefix or bounds');
    ids.add(operationId);
    shapes.add(shape);
    return { operationId, maxBytes, segments: tail.slice(0, -1).split('/') };
  });
}

function match(operations, tail) {
  const parts = tail.split('/');
  for (const operation of operations) {
    if (operation.segments.length !== parts.length) continue;
    const parameters = {};
    const same = operation.segments.every((segment, i) => {
      if (!segment.startsWith('{')) return segment === parts[i];
      parameters[segment.slice(1, -1)] = parts[i];
      return UUID.test(parts[i]);
    });
    if (same) return { operation, parameters };
  }
  return null;
}

/**
 * `handler` must be the strict proxy compiled from the same `reads.operations` and their pinned digest.
 * @param {{ GET: (request: Request) => Promise<Response> }} handler
 * @param {{ profile: string, tenantId: string, reads: import('../../../../../profiles/deployment.ts').ConsumerReads, timeoutMs?: number }} options
 */
export function createConsumerReadBoundary(handler, options) {
  const { profile, tenantId, reads, timeoutMs = CONSUMER_READ_TIMEOUT_MS } = options ?? {};
  if (typeof handler?.GET !== 'function') throw new TypeError('Strict reviewed GET handler required');
  if (typeof profile !== 'string' || !PROFILE.test(profile) || typeof tenantId !== 'string' || !UUID.test(tenantId))
    throw new TypeError('A profile and a canonical tenant are required');
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 5000) throw new TypeError('The deadline cannot grow');
  const operations = compile(profile, reads);
  const { project } = reads;
  return Object.freeze({ async GET(request) {
    let url;
    try { url = new URL(request.url); } catch { return deny(); }
    if (request.method !== 'GET' || url.search || url.hash || url.username || url.password) return deny();
    const parts = /^\/api\/apix\/crm\/tenants\/([^/]+)\/projects\/([^/]+)\/ext\/([^/]+)\/(.+?)\/?$/.exec(url.pathname);
    if (!parts || parts[1] !== tenantId || !UUID.test(parts[2]) || parts[3] !== profile) return deny();
    const found = match(operations, parts[4]);
    if (!found) return deny();
    const bearer = request.headers.get('Authorization');
    if (!bearer || !BEARER.test(bearer)) return guest();
    // Next removes the final slash; the reviewed path has it.
    if (!url.pathname.endsWith('/')) url.pathname += '/';
    let upstream;
    try { upstream = await handler.GET(new Request(url, request)); } catch { return unavailable(); }
    if (upstream.status !== 200) void upstream.body?.cancel?.().catch(() => undefined);
    if (upstream.status === 401) return guest();
    if (upstream.status === 403) return json({ detail: 'Section unavailable.' }, 403);
    if (upstream.status === 406) return json({ detail: 'JSON response required.' }, 406);
    if (upstream.status !== 200) return unavailable();
    const raw = await boundedJson(upstream, request.signal, found.operation.maxBytes, timeoutMs);
    if (raw === null) return unavailable();
    try {
      const body = project(found.operation.operationId, raw, Object.freeze(found.parameters));
      return body !== null && typeof body === 'object' ? json(body, 200) : unavailable();
    } catch { return unavailable(); }
  } });
}
