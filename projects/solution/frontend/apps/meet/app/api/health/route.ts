import { meetSettings } from '../../_lib/settings';

export const dynamic = 'force-dynamic';

/** This process and its settings only. It asks no other server, so a stranger cannot use it to look at one. */
export function GET() {
  const ok = meetSettings() !== null;
  return Response.json({ ok }, { status: ok ? 200 : 503, headers: { 'Cache-Control': 'no-store' } });
}
