import { notFound } from 'next/navigation';
import { SLUG } from '../../_lib/join';
import { meetSettings } from '../../_lib/settings';
import { Guest } from './guest';

/** Asks nothing of the server: whether a link is good is only answered when somebody presses the button. */
export default async function CallPage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const settings = meetSettings();
  if (!settings || !SLUG.test(slug)) notFound();
  return <Guest brand={settings.brand} slug={slug} />;
}
