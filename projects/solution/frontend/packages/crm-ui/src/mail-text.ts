// Splits a plain-text mail body into text and links so a long tracking address does not fill the screen.
// The server writes a link as "text (https://…)" (production_thread.plain_text); bare addresses also occur.
// A link shows only its host, the full address stays in the title; only http and https become links.

export type MailPart = { kind: 'text'; text: string } | { kind: 'link'; href: string; label: string };

const ADDRESS = /\(?(https?:\/\/[^\s()<>‹›]+)\)?/g;

function host(href: string): string | null {
  try {
    const url = new URL(href);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
    return url.hostname.replace(/^www\./, '') || null;
  } catch {
    return null;
  }
}

export function mailParts(body: string): MailPart[] {
  const parts: MailPart[] = [];
  let last = 0;
  const push = (text: string) => {
    if (!text) return;
    const previous = parts[parts.length - 1];
    if (previous?.kind === 'text') previous.text += text;
    else parts.push({ kind: 'text', text });
  };
  for (const match of body.matchAll(ADDRESS)) {
    const whole = match[0];
    const start = match.index ?? 0;
    let href = match[1] ?? '';
    // Trailing sentence punctuation is not part of the address.
    const tail = /[.,;:!?'"]+$/.exec(href)?.[0] ?? '';
    if (tail) href = href.slice(0, -tail.length);
    const label = host(href);
    if (!label) continue;
    const wrapped = whole.startsWith('(') && whole.endsWith(')') && !tail;
    const before = body.slice(last, start);
    // "text (url)" becomes "text ↗host"; an unmatched bracket stays as text.
    push(wrapped ? before.replace(/\s+$/, ' ') : before + (whole.startsWith('(') ? '(' : ''));
    parts.push({ kind: 'link', href, label });
    push(wrapped ? '' : tail + (whole.endsWith(')') && !wrapped ? ')' : ''));
    last = start + whole.length;
  }
  push(body.slice(last));
  return parts;
}
