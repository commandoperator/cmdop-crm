import { djangoOrigin } from '../../../_lib/workspace-upstream.mjs';
import { capped } from './private-stream.mjs';

// The files origin (a Cloudflare Worker on its own cookieless hostname) redeems a one-use link
// here; this route only relays it to Django, which checks the service secret, the link and the reader's grant again.
// It is open only when the deployment names its files origin. Nothing of the browser reaches Django: only the token
// and the secret header. Only Django's three file headers pass; ours are forced. 25 MB, counted mid-stream.

const MB = 1024 * 1024;
const TOKEN = /^[A-Za-z0-9_\-:.]{16,2048}$/;
const SECRET = /^[ -~]{32,256}$/;
const SAFE = /^[ -~]{1,1024}$/;
const FORCED = { "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer" };

const plain = (status, text) =>
  new Response(text, { status, headers: { ...FORCED, "Content-Type": "text/plain; charset=utf-8" } });

export async function relayFile(request, token, options = {}) {
  const maxBytes = options.maxBytes ?? 25 * MB;
  const origin = process.env.CRM_FILES_ORIGIN ?? "";
  const secret = request.headers.get("X-CRM-Files-Secret") ?? "";
  if (!/^https:\/\/[^/]+$/.test(origin) || request.method !== "GET" || !TOKEN.test(token) || !SECRET.test(secret)
      || new URL(request.url).search) return plain(404, "Not found.");
  const stop = new AbortController();
  let upstream;
  try {
    upstream = await fetch(new URL(`/apix/crm/files/${token}/`, djangoOrigin()), {
      headers: { "X-CRM-Files-Secret": secret, Accept: "*/*" }, cache: "no-store", redirect: "error",
      signal: AbortSignal.any([request.signal, stop.signal, AbortSignal.timeout(60_000)]),
    });
  } catch {
    return plain(503, "Busy.");
  }
  if (upstream.status !== 200 || !upstream.body) {
    void upstream.body?.cancel().catch(() => undefined);
    return [410, 413, 503].includes(upstream.status) ? plain(upstream.status, "Unavailable.") : plain(404, "Not found.");
  }
  const headers = new Headers(FORCED);
  for (const name of ["Content-Type", "Content-Disposition", "Content-Security-Policy"]) {
    const value = upstream.headers.get(name);
    if (value !== null && SAFE.test(value)) headers.set(name, value);
  }
  if (!headers.has("Content-Type")) headers.set("Content-Type", "application/octet-stream");
  if (!headers.has("Content-Disposition")) headers.set("Content-Disposition", "attachment");
  return new Response(capped(upstream.body, maxBytes, () => stop.abort()), { status: 200, headers });
}
