import { djangoOrigin } from '../../_lib/workspace-upstream.mjs';
// Fixed, server-side health request only. Not a general API or auth proxy.
// Never forward request headers, cookies, URLs or upstream bodies.
export const dynamic = "force-dynamic";

export async function GET() {
  let ok = false;
  try {
    const response = await fetch(new URL(process.env.CRM_WEB_STAGE === "production" ? "/internal/web-health/" : "/integration/health/", djangoOrigin()), {
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(3000),
    });
    ok = response.ok && (await response.json()).ok === true;
  } catch {
    // Do not expose service addresses or exception details.
  }
  return Response.json({ ok }, {
    status: ok ? 200 : 503,
    headers: { "Cache-Control": "no-store" },
  });
}
