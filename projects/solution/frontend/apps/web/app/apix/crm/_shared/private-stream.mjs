import { isDeploymentProfile } from '../../../_lib/deployment-profile.mjs';
import { djangoOrigin } from '../../../_lib/workspace-upstream.mjs';
import { uuid } from './private-read.mjs';

// conversation-files U0 (shared with calls M7, the call audio): one GET that pipes bytes from Django to the browser and
// keeps nothing. Same admission as `readPrivate` (profile, tenant, bearer) plus a same-origin fetch; no query, no
// `Range` (Django answers 200 with the whole file); a size cap enforced on the header and mid-stream; a timeout; the
// browser's abort cancels the upstream read. Only six response headers pass, and three of them are forced here.
// Not served in preview or production: Django mounts no byte route there yet.

const MB = 1024 * 1024;
const safeHeader = /^[ -~]{1,512}$/;
const base = { "Cache-Control": "private, no-store", Vary: "Authorization", "X-Content-Type-Options": "nosniff" };

function json(body, status, extra = {}) {
  return Response.json(body, { status, headers: { ...base, ...extra } });
}

function admitted(tenant) {
  const stage = process.env.CRM_WEB_STAGE;
  if (stage === "rc" || stage === "production") return false;
  const own = process.env.CRM_WEB_TENANT_ID ?? "";
  return isDeploymentProfile(process.env.CRM_WEB_PROFILE) && uuid.test(own) && tenant.toLowerCase() === own.toLowerCase();
}

/** The response headers that may pass: a type, a length, a disposition and a CSP from Django; the rest are ours. */
function passHeaders(upstream) {
  const out = new Headers(base);
  for (const name of ["Content-Type", "Content-Length", "Content-Disposition", "Content-Security-Policy"]) {
    const value = upstream.headers.get(name);
    if (value !== null && safeHeader.test(value)) out.set(name, value);
  }
  if (!out.has("Content-Type")) out.set("Content-Type", "application/octet-stream");
  // A file never runs as a page of our origin, even if Django forgot to say so.
  if (!out.has("Content-Security-Policy")) out.set("Content-Security-Policy", "sandbox; default-src 'none'");
  if (!out.has("Content-Disposition")) out.set("Content-Disposition", "attachment");
  return out;
}

/** Counts bytes on the way through and fails the stream past the cap: a lying Content-Length cannot pass more. */
export function capped(body, maxBytes, cancelUpstream) {
  let seen = 0;
  return body.pipeThrough(new TransformStream({
    transform(chunk, controller) {
      seen += chunk.byteLength;
      if (seen > maxBytes) {
        cancelUpstream();
        controller.error(new Error("too large"));
        return;
      }
      controller.enqueue(chunk);
    },
  }));
}

/**
 * @param {Request} request
 * @param {string[]} ids  tenant first, then the route's other identifiers
 * @param {string} path   Django path, built by the route from checked ids
 * @param {string} subject  word for refusals ("File", "Recording")
 * @param {{ maxBytes?: number, timeoutMs?: number }} [options]
 */
export async function streamPrivate(request, ids, path, subject, options = {}) {
  const maxBytes = options.maxBytes ?? 25 * MB;
  const timeoutMs = options.timeoutMs ?? 60_000;
  if (ids.length === 0 || !ids.every(id => uuid.test(id)) || !admitted(ids[0])) return json({ detail: "Not found." }, 404);
  const bearer = request.headers.get("Authorization");
  if (!bearer || !/^Bearer [^\s,]+$/i.test(bearer)) {
    return json({ detail: "Authentication required." }, 401, { "WWW-Authenticate": "Bearer" });
  }
  const site = request.headers.get("Sec-Fetch-Site");
  if (site !== null && site !== "same-origin") return json({ detail: subject + " unavailable." }, 403);
  if (new URL(request.url).search) return json(["Unexpected query."], 400);

  const stop = new AbortController();
  const signal = AbortSignal.any([request.signal, stop.signal, AbortSignal.timeout(timeoutMs)]);
  const busy = () => json({ detail: subject + " service is busy. Try again later." }, 503, { "Retry-After": "30" });
  let upstream;
  try {
    upstream = await fetch(new URL(path, djangoOrigin()), {
      headers: { Authorization: bearer, Accept: "*/*" }, cache: "no-store", redirect: "error", signal,
    });
  } catch {
    return busy();
  }
  const refuse = (response) => { void upstream.body?.cancel().catch(() => undefined); return response; };
  if (upstream.status === 401) return refuse(json({ detail: "Authentication required." }, 401, { "WWW-Authenticate": "Bearer" }));
  if (upstream.status === 403) return refuse(json({ detail: subject + " unavailable." }, 403));
  if (upstream.status === 404 || upstream.status === 410) return refuse(json({ detail: subject + " is no longer available." }, 404));
  if (upstream.status === 413) return refuse(json({ detail: subject + " is too large to open here." }, 413));
  if (upstream.status !== 200 || !upstream.body) return refuse(busy());
  const length = upstream.headers.get("Content-Length");
  if (length !== null && (!/^\d{1,12}$/.test(length) || Number(length) > maxBytes)) {
    return refuse(json({ detail: subject + " is too large to open here." }, 413));
  }
  return new Response(capped(upstream.body, maxBytes, () => stop.abort()), { status: 200, headers: passHeaders(upstream) });
}
