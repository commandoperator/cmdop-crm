/**
 * Today and Sales stage gates, before Next streams private layouts.
 * A nested React server-component notFound() can be rendered after a 200
 * streaming header, so the default-off host needs an EARLY real HTTP 404.
 * These are narrow route-availability gates, not JWT authorization. The page
 * itself still checks profile/tenant/project; Django checks every real grant.
 * Next 16: one root-level proxy.ts file, scoped to this single page family.
 */
import { NextResponse } from 'next/server.js';
import type { NextRequest } from 'next/server';

export const config = {
  matcher: ['/desk/:projectId/today/:path*', '/desk/:projectId/sales/:path*'],
};

export function proxy(request: NextRequest): Response {
  const isSales = /^\/desk\/[^/]+\/sales(?:\/|$)/.test(request.nextUrl.pathname);
  const admitted = isSales
    ? process.env.CRM_WEB_SALES_HOST === 'enabled'
    : process.env.CRM_WEB_TODAY_HOST === 'enabled';
  if (!admitted) {
    return new Response('Not found.', {
      status: 404,
      headers: { 'Cache-Control': 'private, no-store', 'Content-Type': 'text/plain; charset=utf-8' },
    });
  }
  // Each feature may be enabled only by a separately admitted private stage;
  // this does not grant account/JWT rights, route mutation or any send command.
  return NextResponse.next();
}
