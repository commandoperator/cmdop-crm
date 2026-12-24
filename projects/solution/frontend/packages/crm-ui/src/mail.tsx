import { mailParts } from './mail-text';

/**
 * One message body as plain text with safe links, for the Thread tab of the accepted desk (`ObligationDesk`).
 * Only http(s) links become anchors; they open in a new tab without referrer. No markup from the message is rendered.
 */
export function MailBody({ body, truncated = false }: { body: string; truncated?: boolean }) {
  return (
    <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">
      {mailParts(body).map((part, index) => part.kind === 'text' ? part.text : (
        <a key={index} href={part.href} title={part.href} target="_blank" rel="noopener noreferrer nofollow"
          referrerPolicy="no-referrer">
          {part.label}&nbsp;↗
        </a>
      ))}
      {truncated ? (
        <span className="mt-2 block text-sm text-muted-foreground">
          Message shortened. Open the original in your mailbox to read the rest.
        </span>
      ) : null}
    </p>
  );
}
