import type { Metadata, Viewport } from 'next';
import type { ReactNode } from 'react';
import { meetSettings } from './_lib/settings';
import './globals.css';

// Rendered per request: the scripts carry that request's nonce.
export const dynamic = 'force-dynamic';
export const viewport: Viewport = { width: 'device-width', initialScale: 1, viewportFit: 'cover' };
export function generateMetadata(): Metadata {
  return { title: `Video call · ${meetSettings()?.brand ?? ''}`, robots: { index: false, follow: false } };
}

export default function MeetLayout({ children }: { children: ReactNode }) {
  return <html lang="en" className="dark"><body>{children}</body></html>;
}
