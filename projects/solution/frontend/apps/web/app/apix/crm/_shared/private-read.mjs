import { isDeploymentProfile } from '../../../_lib/deployment-profile.mjs';
import { djangoOrigin } from '../../../_lib/workspace-upstream.mjs';
export const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
const headers = { "Cache-Control": "private, no-store", Vary: "Authorization, Accept" };

function enabled() {
  return isDeploymentProfile(process.env.CRM_WEB_PROFILE)
    && uuid.test(process.env.CRM_WEB_TENANT_ID ?? "");
}

function json(body, status, extra = {}) {
  return Response.json(body, { status, headers: { ...headers, ...extra } });
}

// Query policy: `true` allows one canonical `after` cursor (the original behaviour). An object may also allow one canonical lowercase `revision_id` that pins a draft
// revision, fix upstream parameters the browser cannot set, and name a parameter with the only words it may hold (`choices`).
function queryPolicy(option) {
  return typeof option === "object" && option !== null
    ? { after: !!option.after, revision: !!option.revision, fixed: option.fixed ?? {},
        timeoutMs: option.timeoutMs ?? 5000, choices: option.choices ?? {} }
    : { after: !!option, revision: false, fixed: {}, timeoutMs: 5000, choices: {} };
}

// The route supplies its fixed path builder and its allowlist of response fields.
/**
 * @param {Request} request
 * @param {string[]} ids
 * @param {string} path
 * @param {string} subject
 * @param {(body: any, after: string | null, revision: string | null) => unknown} project
 * @param {boolean | { after?: boolean, revision?: boolean, fixed?: Record<string, string>, timeoutMs?: number, choices?: Record<string, string[]> }} [allowAfter]
 */
export async function readPrivate(request, ids, path, subject, project, allowAfter = false) {
  const policy = queryPolicy(allowAfter);
  const rcInbox = (process.env.CRM_WEB_STAGE === "rc" || process.env.CRM_WEB_STAGE === "production") && (
    path === `/apix/crm/tenants/${ids[0]}/workspace/inbox/projects/` ||
    path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/workspace/inbox/inquiries/` ||
    path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/workspace/inbox/threads/` ||
    // Settings: how Sales is set up in the project, only where Sales is on.
    (process.env.CRM_WEB_SALES_HOST === "enabled" && path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/sales/schema/`) ||
    // V2 Settings: the viewer's own mailboxes in the project.
    path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/workspace/inbox/settings/` ||
    (ids.length === 3 && path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/workspace/inbox/threads/${ids[2]}/`) ||
    (ids.length === 3 && path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/directory/contact/${ids[2]}/channels/`) ||
    // The draft of a reply and what became of it, only where sending is switched on.
    (process.env.CRM_WEB_REPLIES === "enabled" && (
      (ids.length === 3 && path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/inquiries/${ids[2]}/draft/`) ||
      (ids.length === 4 && path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/inquiries/${ids[2]}/receipts/${ids[3]}/`))) ||
    // Duplicates of one person, and the review of a merge.
    (ids.length === 3 && path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/directory/contact/${ids[2]}/duplicates/`) ||
    (ids.length === 4 && path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/directory/contact/${ids[2]}/merge/${ids[3]}/`) ||
    // Notes beside one record.
    (ids.length === 3 && ['contact', 'company', 'lead', 'deal'].some(kind =>
      path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/notes/${kind}/${ids[2]}/`)) ||
    // Calls, only where the section is switched on (CRM_WEB_CALLS_HOST).
    (process.env.CRM_WEB_CALLS_HOST === "enabled" && ["access/", "list/", ...(ids.length === 3 ? [`rooms/${ids[2]}/`] : [])].some(tail =>
      path === `/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/calls/${tail}`)) ||
    // People: the project's directory reads. Writes have their own routes through private-write.mjs.
    /^\/apix\/crm\/tenants\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/directory\/(?:contact|company)\/(?:[0-9a-f-]{36}\/(?:affiliations\/)?)?$/.test(path)
      && path.startsWith(`/apix/crm/tenants/${ids[0]}/projects/${ids[1]}/directory/`));
  if (!ids.every(id => uuid.test(id)) || (!rcInbox &&
      (!enabled() || ids[0].toLowerCase() !== process.env.CRM_WEB_TENANT_ID.toLowerCase()))) return json({ detail: "Not found." }, 404);
  const bearer = request.headers.get("Authorization");
  const guest = () => json({ detail: "Authentication required." }, 401, { "WWW-Authenticate": "Bearer" });
  if (!bearer || !/^Bearer [^\s,]+$/i.test(bearer)) return guest();
  const incoming = new URL(request.url);
  let after = null;
  let revision = null;
  const upstream = new URL(path, djangoOrigin());
  if (incoming.search) {
    const seen = new Set();
    for (const [name, value] of incoming.searchParams) {
      if (seen.has(name)) return json(["Unexpected query."], 400);
      seen.add(name);
      if (name === "after" && policy.after && uuid.test(value) && value === value.toLowerCase()) {
        after = value;
      } else if (name === "revision_id" && policy.revision && uuid.test(value) && value === value.toLowerCase()) {
        revision = value;
        upstream.searchParams.set("revision_id", value);
      } else if (Object.hasOwn(policy.choices, name) && policy.choices[name].includes(value)) {
        upstream.searchParams.set(name, value);
      } else {
        return json(["Unexpected query."], 400);
      }
    }
    if (after) upstream.searchParams.set("after", after);
  }
  for (const [name, value] of Object.entries(policy.fixed)) upstream.searchParams.set(name, value);
  const unavailable = () => json({ detail: subject + " service unavailable." }, 503);
  try {
    const response = await fetch(upstream, {
      headers: { Authorization: bearer, Accept: request.headers.get("Accept") ?? "application/json" },
      cache: "no-store", redirect: "error",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(policy.timeoutMs)]),
    });
    if (response.status === 401) return guest();
    if (response.status === 403) return json({ detail: subject + " unavailable." }, 403);
    if (response.status === 406) return json({ detail: "JSON response required." }, 406);
    if (response.status !== 200) return unavailable();
    const result = project(await response.json(), after, revision);
    return result ? json(result, 200) : unavailable();
  } catch {
    return unavailable();
  }
}

// Next otherwise synthesizes HEAD by executing the private GET.
export function privateHead() {
  if (!enabled()) return new Response(null, { status: 404, headers });
  return new Response(null, { status: 405, headers: { ...headers, Allow: "GET" } });
}
