import { Button } from '@djangocfg/ui-core/components';
import { Phone, Video } from 'lucide-react';
import { callStateWords, type ThreadCall } from './model';

/**
 * A call as a row of a conversation: a centred card with the kind and length, when, its state and the
 * summary's first line. A live call offers Join; Open call goes to the call. A handler not given draws no button.
 */
export function CallCard({ call, time, onOpen, onJoin }: Readonly<{
  call: ThreadCall; time: string; onOpen?: () => void; onJoin?: () => void;
}>) {
  const live = call.state === 'live';
  return (
    <div className="cv-call grid justify-items-center gap-1 rounded-lg border border-border px-4 py-3 text-center">
      <p className="flex items-center gap-2 text-sm font-semibold">
        {live ? <span aria-hidden className="size-2 rounded-full bg-destructive" /> : <Phone aria-hidden className="size-3.5" />}
        {call.title}
      </p>
      <p className="text-xs text-muted-foreground"><time>{time}</time> · {callStateWords[call.state]}</p>
      {call.summary ? <p className="line-clamp-1 text-sm">{call.summary}</p> : null}
      {(live && onJoin) || onOpen ? (
        <div className="flex items-center gap-3">
          {live && onJoin ? <Button size="sm" onClick={onJoin}><Video aria-hidden />Join</Button> : null}
          {onOpen ? <Button variant="link" size="sm" className="h-auto px-0" onClick={onOpen}>Open call</Button> : null}
        </div>
      ) : null}
    </div>
  );
}
