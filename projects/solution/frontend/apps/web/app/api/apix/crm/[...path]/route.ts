import { resolveWorkspace } from '../../../../_workspace/config.ts';
import { findProfile } from '../../../../_workspace/deployment.ts';
import { djangoOrigin } from '../../../../_lib/workspace-upstream.mjs';
/**
 * One exact CRM browser route. Always: eight independently reviewed GETs.
 * It adds four independent Assistant GETs behind three absent-by-default
 * integration-only read flags and a separate static twelve-op digest.
 * Five versioned POST/PUT operations exist in a separately pinned,
 * strict-v3 manifest ONLY behind three explicit server-owned integration gates.
 * All persistent stages retain POST/PUT 404. A flag does NOT grant a Django
 * JWT, business permission, human approval or final-stage confirmation.
 * The assistant of a production deployment (CRM_WEB_ASSISTANT, off by default): four reads and three commands, own digest.
 * A deployment's own section reads (`/ext/<profile>/`) come from its profile with their own pinned digest.
 * There is no second catch-all handler or raw backend proxy.
 */
import { createApiProxyRoute } from '@djangocfg/nextjs/api-proxy';
import { createScopedReadBoundary } from '../../../../_lib/gateway/scoped-json-read.mjs';
import { createObligationsReadBoundary } from '../../../../_lib/gateway/obligations-read.mjs';
import { createSalesReadBoundary } from '../../../../_lib/gateway/sales-read-projection.mjs';
import { createSalesListBoundary } from '../../../../_lib/gateway/sales-list-projection.mjs';
import { createSourceOnlySalesWriteBoundary } from '../../../../_lib/gateway/sales-write-boundary.mjs';
import { createConsumerReadBoundary, isConsumerReadPath } from '../../../../_lib/gateway/consumer-read-boundary.mjs';
import { createAssistantReadBoundary } from '../../../../_lib/gateway/assistant-read-projection.mjs';
import { sourceOnlyTwelveAssistantReadOperations, approvedAC7b1aSha256 } from '../../../../_lib/gateway/assistant-read-reviewed-operations.mjs';
import { approvedAssistantSha256, assistantAdmitted, assistantOperations, isAssistantPath } from '../../../../_lib/gateway/assistant-operations.mjs';
import { ASSISTANT_REQUEST_BYTES, createAssistantWriteBoundary } from '../../../../_lib/gateway/assistant-write-boundary.mjs';
import { sourceOnlyThirteenOperations, approvedS2b2aSha256 } from '../../../../_lib/gateway/sales-write-reviewed-candidate.mjs';
import { approvedLeadMarkSha256, leadMarkAdmitted, leadMarkOperations, leadMarks } from '../../../../_lib/gateway/lead-mark-reviewed-operation.mjs';
import { approvedSha256, reviewedOperations } from '../../../../_lib/gateway/reviewed-operations.ts';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const privateHeaders = { 'Cache-Control': 'private, no-store', Vary: 'Authorization, Accept' };
const deny = () => Response.json({ detail: 'Not found.' }, { status: 404, headers: privateHeaders });

/**
 * The organization a request may name. A deployment for one organization pins it (CRM_WEB_TENANT_ID) and refuses any other. One for
 * several has no pin: then it is the path's own, and Django checks the person's grant in it on every call. Only the deployed stages.
 */
const organizationPath = /^\/api\/apix\/crm\/tenants\/([0-9a-f-]{36})\/projects\/[0-9a-f-]{36}\/(?:sales|ext)\//;
function organizationOf(request: Request): string | undefined {
  if (process.env.CRM_WEB_TENANT_ID) return process.env.CRM_WEB_TENANT_ID;
  if (process.env.CRM_WEB_STAGE !== 'rc' && process.env.CRM_WEB_STAGE !== 'production') return undefined;
  return organizationPath.exec(new URL(request.url).pathname)?.[1];
}

// Next 16 normalizes a terminal '/' on these exact reviewed GET routes.
// Restore it only for these reviewed GET shapes, BEFORE the unchanged strict
// framework compiler. No wildcard or query rewrite is permitted.
const reviewedCanonical = /^\/api\/apix\/crm\/tenants\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/(?:directory-access|workspace\/inbox|workspace\/obligations|sales\/(?:access|leads|board|leads\/[0-9a-f-]{36}|deals\/[0-9a-f-]{36}))$/;
function canonicalRead(request: Request): Request {
  const current = new URL(request.url);
  // Next removes the trailing slash even when a reviewed GET has a query.
  // Restore only the exact reviewed PATH; the strict framework compiler and
  // product projector independently reject any unapproved query afterwards.
  if (request.method !== 'GET' || current.hash || !reviewedCanonical.test(current.pathname)) return request;
  current.pathname += '/';
  return new Request(current, request);
}

// an Assistant read has its own consented method/path/query and one
// independent integration-only gate. This never enables public OAuth MCP,
// Ask/Stop/Decide, paid CLI or the five separately held Sales mutations.
function integrationAssistantReadsAdmitted(): boolean {
  return process.env.CRM_WEB_STAGE === 'integration'
    && process.env.CRM_WEB_ASSISTANT_HOST === 'enabled'
    && process.env.CRM_WEB_ASSISTANT_READS === 'enabled';
}

const assistantPrefix = /^\/api\/apix\/crm\/tenants\/[^/]+\/projects\/[^/]+\/assistant\//;
const assistantCanonical = /^\/api\/apix\/crm\/tenants\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/assistant\/(?:access|threads|threads\/[0-9a-f-]{36}|runs\/[0-9a-f-]{36}\/events|proposals\/[0-9a-f-]{36})$/;
function canonicalAssistantRead(request: Request): Request {
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.hash || !assistantCanonical.test(url.pathname)) return request;
  url.pathname += '/';
  return new Request(url, request);
}

export async function GET(request: Request): Promise<Response> {
  // No implicit public origin from X-Forwarded-Host or the incoming browser URL.
  const profile = process.env.CRM_WEB_PROFILE;
  const rcInbox = (process.env.CRM_WEB_STAGE === 'rc' || process.env.CRM_WEB_STAGE === 'production')
    ? /^\/api\/apix\/crm\/tenants\/([0-9a-f-]{36})\/projects\/[0-9a-f-]{36}\/(?:workspace\/inbox|workspace\/obligations|directory-access)\/?$/.exec(new URL(request.url).pathname)
    : null;
  const tenantId = rcInbox?.[1] ?? organizationOf(request);
  const publicOrigin = process.env.CRM_WEB_PUBLIC_ORIGIN;
  const secret = process.env.CRM_WEB_PROXY_VISITOR_SECRET;
  if (!resolveWorkspace(profile) || !tenantId || !publicOrigin
      || !secret || Buffer.byteLength(secret) < 32) return deny();
  try {
    // This branch never changes the existing eight-GET digest or the normal
    // product GET path. The independent Assistant gate is OFF in ALL tracked
    // environments. Django remains actual JWT/assistant_use owner.
    if (assistantPrefix.test(new URL(request.url).pathname)) {
      const deployed = assistantAdmitted();
      if (!deployed && !integrationAssistantReadsAdmitted()) return deny();
      const assistantProxy = createApiProxyRoute({
        internalOrigin: deployed ? djangoOrigin() : 'http://django:8000',
        publicOrigin,
        reviewed: deployed ? { operations: assistantOperations, approvedSha256: approvedAssistantSha256 } : {
          operations: sourceOnlyTwelveAssistantReadOperations,
          approvedSha256: approvedAC7b1aSha256,
        },
        maxBody: 0,
        timeoutMs: 5000,
        visitorHeader: { secret, resolve: () => null },
      });
      return await createAssistantReadBoundary(assistantProxy, {profile, tenantId, proposals: deployed})
        .GET(canonicalAssistantRead(request));
    }
    // The deployment's own section reads: its profile declares them with the digest their reviewer pinned.
    // Core's profiles declare none. Behind the Sales host gate, because every such section reads Sales data.
    if (isConsumerReadPath(new URL(request.url).pathname)) {
      const reads = findProfile(profile)?.reads;
      if (!profile || !reads || process.env.CRM_WEB_SALES_HOST !== 'enabled') return deny();
      const ownReads = createApiProxyRoute({
        internalOrigin: djangoOrigin(),
        publicOrigin,
        reviewed: { operations: reads.operations, approvedSha256: reads.approvedSha256 },
        maxBody: 0,
        timeoutMs: 5000,
        visitorHeader: { secret, resolve: () => null },
      });
      return await createConsumerReadBoundary(ownReads, { profile, tenantId, reads }).GET(request);
    }
    const strict = createApiProxyRoute({
      internalOrigin: djangoOrigin(),
      publicOrigin,
      reviewed: { operations: reviewedOperations, approvedSha256 },
      maxBody: 0,
      timeoutMs: 5000,
      visitorHeader: { secret, resolve: () => null },
    });
    const canonical = canonicalRead(request);
    // Third read has a dedicated streaming cap (256KiB) and its own strict
    // source/item projector. The two prior 4KiB boundaries remain untouched.
    const pathname = new URL(canonical.url).pathname;
    if (pathname.endsWith('/workspace/obligations/')) {
      return await createObligationsReadBoundary(strict, { profile, tenantId }).GET(canonical);
    }
    // One existing Next route, one independently pinned strict framework
    // compiler. Each reviewed Sales read uses its own product body projector;
    // the five Sales commands still have NO request handler or browser grant.
    if (/^\/api\/apix\/crm\/tenants\/[^/]+\/projects\/[^/]+\/sales\//.test(pathname)) {
      if (/\/sales\/(?:leads|board)\/$/.test(pathname)) {
        return await createSalesListBoundary(strict, { profile, tenantId }).GET(canonical);
      }
      return await createSalesReadBoundary(strict, { profile, tenantId }).GET(canonical);
    }
    return await createScopedReadBoundary(strict, { profile, tenantId }).GET(canonical);
  } catch {
    return deny();
  }
}

// Explicit integration stage AND page host AND independently reviewed command
// activation, all literal exact values. A default-off build has all three
// absent, including public preview and production. This is a code admission gate,
// never an authorization or a substitute for real per-command human review.
function integrationSalesWritesAdmitted(): boolean {
  return process.env.CRM_WEB_STAGE === 'integration'
    && process.env.CRM_WEB_SALES_HOST === 'enabled'
    && process.env.CRM_WEB_SALES_MUTATIONS === 'enabled';
}

async function assistantCommand(request: Request): Promise<Response> {
  const profile = process.env.CRM_WEB_PROFILE;
  const tenantId = process.env.CRM_WEB_TENANT_ID;
  const publicOrigin = process.env.CRM_WEB_PUBLIC_ORIGIN;
  const secret = process.env.CRM_WEB_PROXY_VISITOR_SECRET;
  if (!assistantAdmitted() || !resolveWorkspace(profile) || !tenantId || !publicOrigin
      || !secret || Buffer.byteLength(secret) < 32) return deny();
  try {
    const strict = createApiProxyRoute({
      internalOrigin: djangoOrigin(),
      publicOrigin,
      reviewed: { operations: assistantOperations, approvedSha256: approvedAssistantSha256 },
      maxBody: ASSISTANT_REQUEST_BYTES,
      timeoutMs: 5000,
      visitorHeader: { secret, resolve: () => null },
    });
    return await createAssistantWriteBoundary(strict, { profile: profile!, tenantId, publicOrigin }).POST(request);
  } catch {
    return Response.json({ detail: 'Assistant service unavailable.' }, {
      status: 503, headers: { ...privateHeaders, Vary: 'Authorization, Origin, Accept' },
    });
  }
}

async function writeCommand(request: Request, method: 'POST' | 'PUT'): Promise<Response> {
  const mark = request ? leadMarkAdmitted(request) : false;
  if (!mark && !integrationSalesWritesAdmitted()) return deny(); // Even a missing request must fail closed.
  const profile = process.env.CRM_WEB_PROFILE;
  const tenantId = organizationOf(request);
  const publicOrigin = process.env.CRM_WEB_PUBLIC_ORIGIN;
  const secret = process.env.CRM_WEB_PROXY_VISITOR_SECRET;
  if (!resolveWorkspace(profile) || !tenantId || !publicOrigin ||
      !secret || Buffer.byteLength(secret) < 32) return deny();
  try {
    // Same physical Next route and installed Django-CFG strict policy compiler
    // as GET. The read-only eight-GET digest is never widened/recomputed.
    // Only this independently reviewed 13-op static policy can ever carry a
    // write. The body projector still refuses confirmFinal=true.
    const strict = createApiProxyRoute({
      internalOrigin: mark ? djangoOrigin() : 'http://django:8000',
      publicOrigin,
      reviewed: mark ? { operations: leadMarkOperations, approvedSha256: approvedLeadMarkSha256 } : {
        operations: sourceOnlyThirteenOperations,
        approvedSha256: approvedS2b2aSha256,
      },
      maxBody: 12288,
      timeoutMs: 5000,
      visitorHeader: { secret, resolve: () => null },
    });
    const boundary = createSourceOnlySalesWriteBoundary(strict, {
      profile, tenantId, publicOrigin,
      requestBytes: 12288, responseBytes: 4096, timeoutMs: 3000, marks: mark ? leadMarks : null,
    });
    return method === 'POST' ? await boundary.POST(request) : await boundary.PUT(request);
  } catch {
    // An unknown outcome may have committed. Never auto-retry.
    return Response.json({ detail: 'Sales service unavailable.' }, {
      status: 503, headers: { ...privateHeaders, Vary: 'Authorization, Origin, Accept' },
    });
  }
}

// Preserve explicit HEAD/OPTIONS/other-method denial and no automatic 405/HEAD.
export const HEAD = deny;
export const OPTIONS = deny;
export async function POST(request: Request): Promise<Response> {
  if (request && isAssistantPath(new URL(request.url).pathname)) return assistantCommand(request);
  return writeCommand(request, 'POST');
}
export async function PUT(request: Request): Promise<Response> {
  return writeCommand(request, 'PUT');
}
export const PATCH = deny;
export const DELETE = deny;
