import * as deployment from '@reforms-crm/deployment-profiles';

import { djangoOrigin } from './workspace-upstream.mjs';
/** Same-origin transport for Django-CFG accounts. Django owns provider discovery, state and sessions. */
const reads = new Set(['oauth/providers', 'otp/consent-policy', 'profile', 'workspace']);
// The organization of one project page: a canonical lowercase UUID, nothing else.
const projectWorkspace = /^workspace\/projects\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
// A second factor: its code, a backup code, and its setup as a step of a sign-in that requires one. Managing devices stays closed.
const totpWrites = new Set(['verify', 'verify/backup', 'setup/required', 'setup/required/confirm']);
const candidateWrites = new Set(['token', 'token/refresh', 'token/blacklist']);
const productionWrites = new Set(['oauth/google/authorize', 'oauth/google/callback', 'token/refresh', 'token/blacklist', 'otp/request', 'otp/verify']);
// The deployment's public origin; a malformed value admits no production request at all.
const exactOrigin = /^https:\/\/[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$/;
const productionOrigin = exactOrigin.test(deployment.productionOrigin) ? deployment.productionOrigin : null;
// Most deployments have no candidate stage and do not name these.
const previews = ((deployment as { previewOrigins?: readonly string[] }).previewOrigins ?? []).filter(origin => exactOrigin.test(origin));
const publicCandidate = previews[0] ?? null;
const candidateOrigins = new Set(previews);

// Navigation only. Never derive the destination from the request, form fields or return URL.
export function liveSignInFromPreview() {
  return process.env.CRM_WEB_STAGE === 'rc' && publicCandidate !== null && process.env.CRM_WEB_PUBLIC_ORIGIN === publicCandidate
    ? productionOrigin : null;
}

const headers = { 'Cache-Control': 'private, no-store', 'Content-Type': 'application/json', Vary: 'Authorization' };
const error = (status: number) => Response.json({ detail: 'Request unavailable.' }, { status, headers });

// Who is asking, for Django's per-address limits. Both headers go on as the edge wrote them: Django believes them only
// when the nearest hop outside our own networks is Cloudflare. Without them every visitor shares this server's address,
// and one stranger could use up the sign-in limit for all.
// For limits only, never for access rules or audit: a container on the proxy's network can claim any address here.
const addresses = /^[0-9a-f:., ]{1,512}$/i;
function visitorHops(request: Request, outgoing: Headers) {
  const hops = request.headers.get('x-forwarded-for');
  if (!hops || !addresses.test(hops)) return;
  outgoing.set('X-Forwarded-For', hops);
  const client = request.headers.get('cf-connecting-ip');
  if (client && addresses.test(client)) outgoing.set('CF-Connecting-IP', client);
}

export async function forwardSignIn(request: Request, operation: string, totp = false) {
  const write = request.method === 'POST';
  const stage = process.env.CRM_WEB_STAGE;
  const origin = process.env.CRM_WEB_PUBLIC_ORIGIN;
  const production = stage === 'production' && productionOrigin !== null && origin === productionOrigin;
  if (!(production || (stage === 'rc' && origin && candidateOrigins.has(origin)))) return error(404);
  const writes = production ? productionWrites : candidateWrites;
  const allowed = totp
    ? production && write && totpWrites.has(operation)
    : (write ? writes : reads).has(operation) || (!write && projectWorkspace.test(operation));
  if (!allowed || new URL(request.url).search) return error(404);
  const outgoing = new Headers({ Accept: 'application/json' });
  if (production) visitorHops(request, outgoing);
  let body: string | undefined;
  if (write) {
    if (!origin || request.headers.get('origin') !== origin) return error(403);
    outgoing.set('Origin', origin);
    if (request.headers.get('content-type')?.split(';')[0]?.trim() !== 'application/json') return error(415);
    const reader = request.body?.getReader();
    if (!reader) return error(400);
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > 8192) { await reader.cancel(); return error(413); }
        chunks.push(value);
      }
      body = Buffer.concat(chunks).toString('utf8');
      const parsed = JSON.parse(body);
      if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') return error(400);
    } catch { return error(400); }
    outgoing.set('Content-Type', 'application/json');
  }
  const auth = request.headers.get('authorization');
  if (auth && /^Bearer [^\s,]+$/i.test(auth)) outgoing.set('Authorization', auth);
  try {
    const reply = await fetch(`${djangoOrigin()}/cfg/${totp ? 'totp' : 'accounts'}/${operation}/`, {
      method: request.method, headers: outgoing, body, cache: 'no-store', redirect: 'error',
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(5000)]),
    });
    if (reply.status === 204) return new Response(null, { status: 204, headers });
    if (!reply.headers.get('content-type')?.startsWith('application/json')) return error(502);
    const response = new Response(reply.body, { status: reply.status, headers });
    if (operation === 'otp/verify' && reply.status === 429) {
      const delay = reply.headers.get('retry-after');
      if (delay && /^\d+$/.test(delay)) response.headers.set('Retry-After', delay);
    }
    return response;
  } catch { return error(503); }
}
