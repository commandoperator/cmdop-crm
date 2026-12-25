import { NextResponse, type NextRequest } from 'next/server';
import { pageHeaders } from './app/_lib/headers';
import { SLUG } from './app/_lib/join';
import { meetSettings } from './app/_lib/settings';

// Paths here are without the base path `/j`.
export const config = { matcher: ['/((?!_next/static/|api/).*)'] };

/** One page exists, `/j/<link>`. Everything else, and everything while the deployment is not set up, is a plain 404. */
export default function proxy(request: NextRequest): Response {
  const settings = meetSettings();
  const slug = /^\/([^/]+)$/.exec(request.nextUrl.pathname)?.[1] ?? '';
  if (!settings || !SLUG.test(slug)) {
    return new Response('Not found.', { status: 404, headers: { 'Cache-Control': 'no-store', 'Content-Type': 'text/plain; charset=utf-8', 'X-Robots-Tag': 'noindex, nofollow' } });
  }
  const nonce = Buffer.from(crypto.getRandomValues(new Uint8Array(16))).toString('base64');
  const headers = pageHeaders(nonce, settings.media, process.env.NODE_ENV === 'development');
  const inward = new Headers(request.headers);
  inward.set('Content-Security-Policy', headers['Content-Security-Policy']!);
  const response = NextResponse.next({ request: { headers: inward } });
  for (const [name, value] of Object.entries(headers)) response.headers.set(name, value);
  return response;
}
