/**
 * Product-owned policy for exactly two CRM reads, mounted only by one strict Next route.
 * Deliberately wraps a separate, exact manifest-backed Django-CFG handler:
 * - local tenant selection and bearer presence are a *preflight*, not JWT verification;
 * - Django authenticates the current actor, checks grants and revalidates the read;
 * - only a bounded, independently validated projection may reach the browser.
 * No cookies, source secrets, arbitrary upstream body, response headers or raw errors escape.
 */
import { isDeploymentProfile } from '../deployment-profile.mjs';

const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const REVISION = /^[0-9a-f]{64}$/;
const PATH = /^\/api\/apix\/crm\/tenants\/([^/]+)\/projects\/([^/]+)\/(directory-access|workspace\/inbox)\/$/;
const RESPONSE_HEADERS = { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" };
const BEARER = /^Bearer [^\s,]+$/i;
const MAX_RESPONSE_BYTES = 4096;
const READ_TIMEOUT_MS = 3000;

function json(detail, status, headers = {}) {
  return Response.json(detail, { status, headers: { ...RESPONSE_HEADERS, ...headers } });
}
const notFound = () => json({ detail: "Not found." }, 404);
const guest = () => json({ detail: "Authentication required." }, 401, { "WWW-Authenticate": "Bearer" });
const subject = kind => kind === "workspace/inbox" ? "Workspace" : "Directory";
const denied = kind => json({ detail: `${subject(kind)} unavailable.` }, 403);
const unavailable = kind => json({ detail: `${subject(kind)} service unavailable.` }, 503);
function closeBody(response) { void response.body?.cancel().catch(() => undefined); }

/** Strictly project the existing reviewed Web response; extra fields are NOT copied. */
export function projectScopedJson(kind, source, tenantId, projectId) {
  if (!source || typeof source !== "object" || Array.isArray(source)) return null;
  if (kind === "directory-access") {
    const { read, create, identityChange, relationChange } = source;
    if (read !== true || typeof create !== "boolean" || typeof identityChange !== "boolean"
        || typeof relationChange !== "boolean") return null;
    return { read: true, create, identityChange, relationChange };
  }
  if (kind === "workspace/inbox") {
    const { tenantId: actualTenant, projectId: actualProject, viewId, viewerId, accessRevision } = source;
    if (actualTenant !== tenantId || actualProject !== projectId || viewId !== "inbox"
        || typeof viewerId !== "string" || !viewerId.trim() || viewerId.length > 128
        || typeof accessRevision !== "string" || !REVISION.test(accessRevision)) return null;
    return { tenantId, projectId, viewId: "inbox", viewerId, accessRevision };
  }
  return null;
}

function readWithAbort(reader, signal) {
  if (signal.aborted) return Promise.reject(signal.reason ?? new Error("aborted"));
  return new Promise((resolve, reject) => {
    const abort = () => {
      void reader.cancel().catch(() => undefined);
      reject(signal.reason ?? new Error("aborted"));
    };
    signal.addEventListener("abort", abort, { once: true });
    reader.read().then(
      value => { signal.removeEventListener("abort", abort); resolve(value); },
      error => { signal.removeEventListener("abort", abort); reject(error); },
    );
  });
}

/** A 200 alone is not a safe response: cap bytes, format, time and schema. */
export async function boundedJson(response, requestSignal, byteCap, timeoutMs) {
  const contentType = response.headers.get("content-type") ?? "";
  if (!/^application\/json(?:\s*;|\s*$)/i.test(contentType)) {
    closeBody(response);
    return null;
  }
  const length = response.headers.get("content-length");
  if (length !== null && (!/^\d+$/.test(length) || Number(length) > byteCap)) {
    closeBody(response);
    return null;
  }
  if (!response.body) return null;
  // AbortSignal.timeout() does not hold Node's event loop open on its own.
  // Use an owned deadline while reading, including when the upstream stalls.
  const deadline = new AbortController();
  const timer = setTimeout(() => deadline.abort(new Error("response deadline")), timeoutMs);
  const signal = AbortSignal.any([requestSignal, deadline.signal]);
  const reader = response.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await readWithAbort(reader, signal);
      if (done) break;
      size += value.byteLength;
      if (size > byteCap) return null;
      chunks.push(value);
    }
    if (size === 0 || (length !== null && Number(length) !== size)) return null;
    const decoded = new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks, size));
    return JSON.parse(decoded);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
    if (size > byteCap || signal.aborted) void reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

/**
 * Return one unmounted GET boundary. The downstream must be a separately
 * pinned strict createApiProxyRoute handler, not a custom fetch or a wildcard.
 * The runtime digest is a separate pinned review and the host owns ingress.
 */
export function createScopedReadBoundary(handlers, options) {
  if (!handlers || typeof handlers.GET !== "function") throw new TypeError("Strict proxy GET handler required");
  const { profile, tenantId, maxResponseBytes = MAX_RESPONSE_BYTES, responseTimeoutMs = READ_TIMEOUT_MS } = options ?? {};
  if (!isDeploymentProfile(profile) || typeof tenantId !== "string" || !UUID.test(tenantId)) {
    throw new TypeError("A configured profile and canonical tenant are required");
  }
  if (!Number.isSafeInteger(maxResponseBytes) || maxResponseBytes < 128 || maxResponseBytes > 8192
      || !Number.isSafeInteger(responseTimeoutMs) || responseTimeoutMs < 1 || responseTimeoutMs > 5000) {
    throw new TypeError("Response bounds cannot be widened or removed");
  }
  return Object.freeze({
    async GET(request) {
      let target;
      try { target = new URL(request.url); } catch { return notFound(); }
      if (request.method !== "GET" || target.search || target.hash || target.username || target.password) return notFound();
      const match = PATH.exec(target.pathname);
      if (!match) return notFound();
      const [, requestedTenant, projectId, kind] = match;
      if (!UUID.test(requestedTenant) || !UUID.test(projectId) || requestedTenant !== tenantId) return notFound();
      const bearer = request.headers.get("Authorization");
      if (!bearer || !BEARER.test(bearer)) return guest();
      let upstream;
      try { upstream = await handlers.GET(request); } catch { return unavailable(kind); }
      if (upstream.status !== 200) closeBody(upstream);
      if (upstream.status === 401) return guest();
      if (upstream.status === 403) return denied(kind);
      if (upstream.status === 406) return json({ detail: "JSON response required." }, 406);
      if (upstream.status !== 200) return unavailable(kind);
      const body = await boundedJson(upstream, request.signal, maxResponseBytes, responseTimeoutMs);
      const projected = projectScopedJson(kind, body, tenantId, projectId);
      return projected ? json(projected, 200) : unavailable(kind);
    },
  });
}
