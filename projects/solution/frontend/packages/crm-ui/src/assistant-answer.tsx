import type { ComponentProps } from 'react';
import { Response } from '@djangocfg/widget-chat/content';

// The assistant's words as Markdown, drawn by Django-CFG's chat (streaming, tables, code). Two elements are ours, because the
// text of a mail or a lead can talk the model into writing them:
// a picture would call its address as soon as it is drawn, and a link can say one address and open another.

/** Never loads anything: the words that stood for the picture. */
function PictureWords({ alt }: { alt?: string }) {
  return <span>{alt ? `[picture: ${alt}]` : '[picture]'}</span>;
}

/** A web or mail address, always with the place it really opens. Anything else is its words only. */
export function answerLink(href: string | undefined): { href: string; place: string } | null {
  let url: URL;
  try { url = new URL(href ?? ''); } catch { return null; }
  if (url.username || url.password) return null;
  if (url.protocol === 'https:' || url.protocol === 'http:') return { href: url.href, place: url.host };
  return url.protocol === 'mailto:' && url.pathname ? { href: url.href, place: decodeURIComponent(url.pathname) } : null;
}

function OpenLink({ href, children }: ComponentProps<'a'>) {
  const link = answerLink(href);
  if (!link) return <span>{children}</span>;
  return (
    <a href={link.href} target="_blank" rel="noopener noreferrer nofollow">
      {children}{children === link.place ? null : <>{' '}<span className="crm-meta">({link.place})</span></>}
    </a>
  );
}

// One object for good: a new one would parse every message again.
const ELEMENTS = { a: OpenLink, img: PictureWords } as unknown as NonNullable<ComponentProps<typeof Response>['components']>;

export function AssistantAnswer({ text }: { text: string }) {
  return <div className="chat-surface crm-assistant-markdown"><Response components={ELEMENTS}>{text}</Response></div>;
}
