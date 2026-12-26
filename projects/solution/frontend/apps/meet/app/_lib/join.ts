/** One guest's join, carried to Django and back. Nothing of the request goes on except the few fields named here. */
import type { MeetSettings } from './settings';

/** The alphabet and the length Django makes links of (cmdop_crm/calls/models.py). */
export const SLUG = /^[a-km-np-z2-9]{12}$/;
const CLAIM = /^[A-Za-z0-9_-]{43}$/;
const ADDRESSES = /^[0-9a-f:., ]{1,512}$/i;
const LIMIT = 2048;
const HEADERS = { 'Cache-Control': 'private, no-store', 'Content-Type': 'application/json', 'X-Robots-Tag': 'noindex, nofollow' };
const say = (status: number, body: unknown = {}) => Response.json(body, { status, headers: HEADERS });

async function small(source: Request | Response, limit: number): Promise<unknown> {
  const reader = source.body?.getReader();
  if (!reader) return null;
  const parts: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) { await reader.cancel(); return null; }
    parts.push(value);
  }
  try { return JSON.parse(Buffer.concat(parts).toString('utf8')) as unknown; } catch { return null; }
}

/** Every refusal but "too often" is the same 403, whatever its cause: the page is no way to try links out. */
export async function forwardJoin(request: Request, slug: string, settings: MeetSettings | null, send: typeof fetch = fetch): Promise<Response> {
  if (!settings || !SLUG.test(slug)) return say(403);
  if (request.headers.get('origin') !== settings.origin || new URL(request.url).search) return say(403);
  if (request.headers.get('content-type')?.split(';')[0]?.trim() !== 'application/json') return say(403);
  const body = await small(request, LIMIT);
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return say(403);
  const { claim = null, ...rest } = body as Record<string, unknown>;
  if (Object.keys(rest).length > 0 || (claim !== null && (typeof claim !== 'string' || !CLAIM.test(claim)))) return say(403);

  const headers = new Headers({ Accept: 'application/json', 'Content-Type': 'application/json', 'X-Forwarded-Proto': 'https' });
  // Django counts attempts per address and believes these only behind the deployment's own edge.
  const hops = request.headers.get('x-forwarded-for');
  const client = request.headers.get('cf-connecting-ip');
  if (hops && ADDRESSES.test(hops)) {
    headers.set('X-Forwarded-For', hops);
    if (client && ADDRESSES.test(client)) headers.set('CF-Connecting-IP', client);
  }
  try {
    const answer = await send(`${settings.django}/calls/join/${slug}/`, {
      method: 'POST', headers, body: JSON.stringify(claim ? { claim } : {}), cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(8000),
    });
    if (answer.status === 429) return say(429);
    if (answer.status !== 200) { await answer.body?.cancel(); return say(answer.status >= 500 ? 503 : 403); }
    const grant = await small(answer, 8192);
    return grant === null ? say(503) : say(200, grant);
  } catch {
    return say(503);
  }
}
