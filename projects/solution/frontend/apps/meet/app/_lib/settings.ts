/**
 * What a deployment tells this page. Read strictly at each request: a missing or malformed value closes the page, it
 * never falls back to another server.
 */
export type MeetSettings = Readonly<{
  brand: string;
  /** This page's own address, https://meet.example. A join is accepted from it alone. */
  origin: string;
  /** Django on the private network, http://name:port. */
  django: string;
  /** The media server the browser connects to, wss://rtc.example. */
  media: string;
}>;

const HOST = '[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+';
const ORIGIN = new RegExp(`^https://${HOST}$`);
const MEDIA = new RegExp(`^wss://${HOST}$`);
const DJANGO = /^http:\/\/[a-z][a-z0-9-]{0,62}:[1-9][0-9]{1,4}$/;

export function meetSettings(env: Readonly<Record<string, string | undefined>> = process.env): MeetSettings | null {
  const brand = env.CRM_MEET_BRAND?.trim() ?? '';
  const origin = env.CRM_MEET_ORIGIN ?? '';
  const django = env.CRM_MEET_DJANGO ?? '';
  const media = env.CRM_MEET_MEDIA ?? '';
  if (!brand || brand.length > 80 || !ORIGIN.test(origin) || !DJANGO.test(django) || !MEDIA.test(media)) return null;
  return { brand, origin, django, media };
}
