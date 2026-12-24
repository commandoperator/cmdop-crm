/**
 * The door of a call link, decided without React so it is tested with plain values. The server
 * (`POST calls/join/<slug>/`) answers a join with one of: a grant (`joined`), `waiting` (a personal
 * link already in use on another device: this one waits for the host), 403 "Join unavailable" for every refusal
 * alike (no oracle: closed, expired, unknown, full, a failed challenge), or 429. The page never learns which refusal.
 */

export type LinkKind = 'personal' | 'general';

export type JoinAnswer =
  | Readonly<{ state: 'joined'; token: string; serverUrl: string; identity: string; claim?: string }>
  | Readonly<{ state: 'waiting' }>;

const TOKEN = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
const CLAIM = /^[A-Za-z0-9_-]{20,128}$/;
const IDENTITY = /^[A-Za-z0-9:_-]{1,128}$/;

/** The server's answer read strictly: anything else is treated as a refusal, never half-used. */
export function readJoinAnswer(body: unknown): JoinAnswer | null {
  if (typeof body !== 'object' || body === null || Array.isArray(body)) return null;
  const value = body as Record<string, unknown>;
  if (value.state === 'waiting' && Object.keys(value).length === 1) return { state: 'waiting' };
  if (value.state !== 'joined') return null;
  const { token, serverUrl, identity, claim } = value;
  if (typeof token !== 'string' || token.length > 4096 || !TOKEN.test(token)) return null;
  if (typeof serverUrl !== 'string' || !/^wss:\/\/[^\s/?#]+(\/[^\s?#]*)?$/.test(serverUrl)) return null;
  if (typeof identity !== 'string' || !IDENTITY.test(identity)) return null;
  if (claim !== undefined && (typeof claim !== 'string' || !CLAIM.test(claim))) return null;
  const extra = Object.keys(value).filter((key) => !['state', 'token', 'serverUrl', 'identity', 'claim'].includes(key));
  if (extra.length > 0) return null;
  return claim === undefined ? { state: 'joined', token, serverUrl, identity } : { state: 'joined', token, serverUrl, identity, claim };
}

/**
 * The name the server put in the room token, for the greeting only ("Hello, Anna"). The token is not verified here:
 * LiveKit verifies it; a name that cannot be read is simply not shown.
 */
export function nameFromToken(token: string): string | null {
  const payload = token.split('.')[1];
  if (!payload) return null;
  try {
    const base = payload.replace(/-/g, '+').replace(/_/g, '/');
    const text = new TextDecoder().decode(Uint8Array.from(atob(base + '='.repeat((4 - (base.length % 4)) % 4)), (c) => c.charCodeAt(0)));
    const name = (JSON.parse(text) as { name?: unknown }).name;
    return typeof name === 'string' && name.trim() && name.length <= 80 ? name.trim() : null;
  } catch {
    return null;
  }
}

/** What the door shows. */
export type DoorScreen =
  | Readonly<{ screen: 'welcome'; link: LinkKind }>
  | Readonly<{ screen: 'ready'; name: string | null }>
  | Readonly<{ screen: 'waiting' }>
  | Readonly<{ screen: 'unavailable' }>
  | Readonly<{ screen: 'busy' }>
  | Readonly<{ screen: 'offline' }>;

export type DoorEvent =
  | Readonly<{ kind: 'none' }>
  | Readonly<{ kind: 'answer'; status: number; body: unknown }>
  | Readonly<{ kind: 'network' }>;

/** The screen after the last join attempt: before any, the welcome (name form on a general link). */
export function doorFor(link: LinkKind, event: DoorEvent): DoorScreen {
  if (event.kind === 'none') return { screen: 'welcome', link };
  if (event.kind === 'network') return { screen: 'offline' };
  if (event.status === 429) return { screen: 'busy' };
  if (event.status !== 200) return { screen: 'unavailable' };
  const answer = readJoinAnswer(event.body);
  if (answer === null) return { screen: 'unavailable' };
  if (answer.state === 'waiting') return { screen: 'waiting' };
  return { screen: 'ready', name: nameFromToken(answer.token) };
}

/** The guest form of a general link, checked as the server checks it , so the page refuses early. */
export function guestFormProblem(form: Readonly<{ name: string; email: string; phone: string }>): 'name' | 'email' | 'phone' | null {
  const name = form.name.trim();
  if (name.length < 1 || name.length > 80) return 'name';
  const email = form.email.trim();
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return 'email';
  if (form.phone.trim() && !/^\+?[0-9 ()-]{5,32}$/.test(form.phone.trim())) return 'phone';
  return null;
}
