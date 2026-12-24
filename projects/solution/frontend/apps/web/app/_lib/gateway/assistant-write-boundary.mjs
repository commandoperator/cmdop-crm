/**
 * The three assistant commands through the one closed route: exact path, exact origin, a bearer, a small known body, and an
 * answer rebuilt from known fields. Nothing is retried here: a lost answer may have started a run. The page asks again with the same
 * command id, and Django answers with that run.
 */
import { isDeploymentProfile } from '../deployment-profile.mjs';
import { AssistantRun } from '../api/generated/models/assistantRun.zod.ts';
import { ASSISTANT_READ_LIMITS, projectAssistantRun } from './assistant-read-projection.mjs';
import { boundedJson } from './scoped-json-read.mjs';
import { JSON_ACCEPT, exactPublicOrigin, readCanonicalBody } from './sales-write-boundary.mjs';

const ID = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}', UUID = new RegExp(`^${ID}$`);
const PATH = new RegExp(`^/api/apix/crm/tenants/(${ID})/projects/${ID}/assistant/(?:threads|runs/(${ID})/(stop|decide))/?$`);
const BEARER = /^Bearer [^\s,]{1,4096}$/i;
/** 16 KiB of question, where JSON may write one character as two. */
export const ASSISTANT_REQUEST_BYTES = 36 * 1024;
const QUESTION_BYTES = 16 * 1024;
const HEADERS = Object.freeze({ 'Cache-Control': 'private, no-store', Vary: 'Authorization, Origin, Accept' });
const reply = (status, detail, extra = {}) => Response.json({ detail }, { status, headers: { ...HEADERS, ...extra } });
const deny = () => reply(404, 'Not found.'), unavailable = () => reply(503, 'Assistant service unavailable.');
const guest = () => reply(401, 'Authentication required.', { 'WWW-Authenticate': 'Bearer' });

const only = (x, names) => x !== null && typeof x === 'object' && !Array.isArray(x) &&
  Object.keys(x).length === names.length && names.every(name => Object.hasOwn(x, name));
const id = x => typeof x === 'string' && UUID.test(x);

/** The body as Django gets it, or null. Every field must be there and none may be extra. */
export function assistantCommandBody(kind, x) {
  if (kind === 'stop') return only(x, ['commandId']) && id(x.commandId) ? { commandId: x.commandId } : null;
  if (kind === 'decide') return only(x, ['commandId', 'approval', 'decision']) && id(x.commandId) &&
    typeof x.approval === 'string' && /^[^\u0000-\u001f\u007f]{1,64}$/.test(x.approval) && ['allow', 'deny'].includes(x.decision)
    ? { commandId: x.commandId, approval: x.approval, decision: x.decision } : null;
  if (!only(x, ['commandId', 'threadId', 'question', 'focus']) || !id(x.commandId) || !(x.threadId === null || id(x.threadId)) ||
      typeof x.question !== 'string' || !x.question.trim() || /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(x.question) ||
      new TextEncoder().encode(x.question).length > QUESTION_BYTES) return null;
  if (x.focus !== null && !(only(x.focus, ['kind', 'id']) && ['contact', 'deal', 'lead', 'thread'].includes(x.focus.kind) && id(x.focus.id))) return null;
  return { commandId: x.commandId, threadId: x.threadId, question: x.question,
    focus: x.focus && { kind: x.focus.kind, id: x.focus.id } };
}

/**
 * @param {{ POST: (request: Request) => Promise<Response> }} handler
 * @param {{ profile: string, tenantId: string, publicOrigin: string, timeoutMs?: number }} options
 */
export function createAssistantWriteBoundary(handler, { profile, tenantId, publicOrigin, timeoutMs = 5000 }) {
  if (typeof handler?.POST !== 'function') throw new TypeError('Reviewed POST required');
  if (!isDeploymentProfile(profile) || !UUID.test(tenantId ?? '') || !exactPublicOrigin(publicOrigin))
    throw new TypeError('Configured profile, tenant and origin required');
  return Object.freeze({ async POST(request) {
    const url = new URL(request.url), match = PATH.exec(url.pathname);
    if (!match || match[1] !== tenantId || url.search || url.hash) return deny();
    const runId = match[2] ?? null, kind = match[3] ?? 'ask';
    if (request.headers.get('Origin') !== publicOrigin) return reply(403, 'Forbidden.');
    if (!JSON_ACCEPT.test(request.headers.get('Accept') ?? '')) return reply(406, 'JSON response required.');
    if (!BEARER.test(request.headers.get('Authorization') ?? '')) return guest();
    if (request.headers.get('Content-Type') !== 'application/json') return reply(415, 'JSON body required.');
    const raw = await readCanonicalBody(request, ASSISTANT_REQUEST_BYTES, timeoutMs);
    const body = raw && assistantCommandBody(kind, raw.body);
    if (!body) return reply(400, 'Invalid command.');
    if (!url.pathname.endsWith('/')) url.pathname += '/';
    let upstream;
    try {
      upstream = await handler.POST(new Request(url, {
        method: 'POST', headers: request.headers, body: JSON.stringify(body), signal: request.signal }));
    } catch { return unavailable(); }
    if (upstream.status !== 200) void upstream.body?.cancel().catch(() => undefined);
    if (upstream.status === 400) return reply(400, 'Invalid command.');
    if (upstream.status === 401) return guest();
    if (upstream.status === 403 || upstream.status === 404) return reply(403, 'Assistant unavailable.');
    if (upstream.status === 409) return reply(409, 'The assistant is busy, or this was decided already.');
    if (upstream.status === 429) {
      // The daily limit of a person. The page reads the body; a value that is no plain number of seconds is left out.
      const wait = upstream.headers.get('Retry-After') ?? '';
      const retryAfter = /^[1-9][0-9]{0,5}$/.test(wait) ? Number(wait) : null;
      return Response.json({ detail: 'Assistant limit reached.', retryAfter },
        { status: 429, headers: { ...HEADERS, ...(retryAfter ? { 'Retry-After': wait } : {}) } });
    }
    if (upstream.status !== 200) return unavailable();
    const parsed = AssistantRun.safeParse(await boundedJson(upstream, request.signal, ASSISTANT_READ_LIMITS.thread, timeoutMs));
    if (!parsed.success || !UUID.test(parsed.data.threadId)) return unavailable();
    const run = projectAssistantRun(parsed.data, parsed.data.threadId);
    // Stop answers with the run that was named; a question stays in its conversation. Allowing a read starts another run.
    if (!run || (kind === 'stop' && run.id !== runId) || (kind === 'ask' && body.threadId !== null && run.threadId !== body.threadId))
      return unavailable();
    return Response.json(run, { status: 200, headers: HEADERS });
  } });
}
