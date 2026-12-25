import { isDeploymentProfile } from '../../../_lib/deployment-profile.mjs';
import { uuid } from "./private-read.mjs";
import { djangoOrigin } from "../../../_lib/workspace-upstream.mjs";

const headers = { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" };
const canonical = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;

function enabled() {
  return isDeploymentProfile(process.env.CRM_WEB_PROFILE)
    && uuid.test(process.env.CRM_WEB_TENANT_ID ?? "");
}

function json(body, status, extra = {}) {
  return Response.json(body, { status, headers: { ...headers, ...extra } });
}

const MAX_TEXT_CHARS = 4000;
// A field is "name" (a canonical lowercase UUID), "name:count" (a whole number from 0), "name:flag" (true or false), "name:no" (false only), "name:person" (such a UUID or null), "name:day" (YYYY-MM-DD or null) or "name:text" (a string of at
// most MAX_TEXT_CHARS characters; Django checks its content).
const kinds = {
  uuid: value => typeof value === "string" && canonical.test(value),
  person: value => value === null || (typeof value === "string" && canonical.test(value)),
  // Said once, by the page itself: this deployment records nothing.
  no: value => value === false,
  day: value => value === null || (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)),
  flag: value => typeof value === "boolean",
  count: value => Number.isSafeInteger(value) && value >= 0,
  text: value => typeof value === "string" && [...value].length <= MAX_TEXT_CHARS,
};
const fieldSpec = field => {
  const [name, kind = "uuid"] = field.split(":");
  if (!kinds[kind]) throw new Error("Unknown field kind: " + kind);
  return { name, check: kinds[kind] };
};

/** No body, or a stream that ends without a byte (Next hands a stream over even then). Stops at the first byte. */
async function isEmpty(body) {
  if (body === null) return true;
  const reader = body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return true;
    if (value.length > 0) {
      await reader.cancel();
      return false;
    }
  }
}

// Exactly the named fields, each of its kind, in at most `maxBytes` of JSON (1024 by default: UUIDs only). A repeated
// key is refused before parsing would silently keep the last one.
async function exactBody(request, fields, maxBytes = 1024) {
  // A command without a field may come without a body, as the generated client sends it.
  if (fields.length === 0 && !request.headers.has("Content-Type") && await isEmpty(request.body)) return { body: {} };
  const type = (request.headers.get("Content-Type") ?? "").toLowerCase().replace(/\s+/g, "");
  if (type !== "application/json" && type !== "application/json;charset=utf-8") return { status: 415 };
  const length = Number(request.headers.get("Content-Length") ?? "0");
  if (length > maxBytes) return { status: 400 };
  const bytes = new Uint8Array(await request.arrayBuffer());
  if (bytes.length > maxBytes) return { status: 400 };
  let text;
  let value;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    value = JSON.parse(text);
  } catch {
    return { status: 400 };
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) return { status: 400 };
  const specs = fields.map(fieldSpec);
  const keys = Object.keys(value);
  if (keys.length !== specs.length || !specs.every(({ name }) => keys.includes(name))) return { status: 400 };
  for (const { name, check } of specs) {
    if (!check(value[name])) return { status: 400 };
    // A key inside a string value is escaped (\"name\"), so only a real key matches here.
    if (text.split(JSON.stringify(name)).length !== 2) return { status: 400 };
  }
  return { body: Object.fromEntries(specs.map(({ name }) => [name, value[name]])) };
}

/** The routes of a reply: open in preview and production only where the deployment switched sending on. */
export const repliesOn = () => process.env.CRM_WEB_REPLIES === "enabled";

/**
 * One private POST (or PUT, by name) to a fixed Django path. Bearer only; JSON in and out; a cross-site browser request is refused.
 * @param {Request} request
 * @param {string[]} ids
 * @param {string} path
 * @param {string} subject
 * @param {string[]} fields
 * @param {string} conflict
 * @param {(body: any, sent: Record<string, any>) => unknown} project
 * @param {{ signedStages?: boolean, maxBytes?: number, senderMatch?: boolean, inUse?: Record<string, string>, method?: "POST" | "PUT", invalid?: string, timeoutMs?: number }} [options] signedStages: also open in preview and production, where
 *   the tenant is the path's own and Django checks it; only for a write reviewed for those stages. maxBytes: the JSON
 *   size bound, for a write that carries text. inUse: our words for each reason of Django's 422, for a write that has such refusals.
 *   invalid: our words for a value Django does not accept (its 400), for a write a person types.
 *   timeoutMs: longer than 10 s for a write that Django checks against the live mailbox.
 */
export async function writePrivate(request, ids, path, subject, fields, conflict, project, options = {}) {
  const signed = options.signedStages === true
    && (process.env.CRM_WEB_STAGE === "rc" || process.env.CRM_WEB_STAGE === "production");
  if (!ids.every(id => uuid.test(id)) || (!signed && (!enabled()
      || ids[0].toLowerCase() !== process.env.CRM_WEB_TENANT_ID.toLowerCase()))) return json({ detail: "Not found." }, 404);
  const site = request.headers.get("Sec-Fetch-Site");
  if (site !== null && site !== "same-origin") return json({ detail: "Same-origin request required." }, 403);
  const bearer = request.headers.get("Authorization");
  const guest = () => json({ detail: "Authentication required." }, 401, { "WWW-Authenticate": "Bearer" });
  if (!bearer || !/^Bearer [^\s,]+$/i.test(bearer)) return guest();
  if (new URL(request.url).search) return json(["Unexpected query."], 400);
  const parsed = await exactBody(request, fields, options.maxBytes);
  if (!parsed.body) return json({ detail: parsed.status === 415 ? "JSON request required." : "Invalid request." }, parsed.status);
  const changed = () => json({ detail: "Refresh the saved sender before adding." }, 412);
  const match = options.senderMatch ? request.headers.get("If-Match") : null;
  if (options.senderMatch && !/^"[a-f0-9]{64}"$/.test(match ?? "")) return changed();
  const unavailable = () => json({ detail: subject + " service unavailable." }, 503);
  try {
    const response = await fetch(new URL(path, djangoOrigin()), {
      method: options.method ?? "POST", body: JSON.stringify(parsed.body),
      headers: { Authorization: bearer, "Content-Type": "application/json", Accept: "application/json",
        ...(match ? { "If-Match": match } : {}) },
      cache: "no-store", redirect: "error",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(options.timeoutMs ?? 10000)]),
    });
    if (response.status === 401) return guest();
    if (response.status === 403) return json({ detail: subject + " unavailable." }, 403);
    // Not mounted: no qualified review host in this deployment.
    if (response.status === 404) return json({ detail: subject + " is not available here." }, 404);
    if (options.senderMatch && response.status === 412) return changed();
    if (response.status === 409) return json({ detail: conflict }, 409);
    if (options.invalid && response.status === 400) return json({ detail: options.invalid }, 400);
    if (options.inUse && response.status === 422) {
      const reason = (await response.json())?.reason;
      return typeof reason === "string" && Object.hasOwn(options.inUse, reason) ? json({ detail: options.inUse[reason], reason }, 422) : unavailable();
    }
    if (response.status !== 200) return unavailable();
    const result = project(await response.json(), parsed.body);
    return result ? json(result, 200) : unavailable();
  } catch {
    return unavailable();
  }
}
