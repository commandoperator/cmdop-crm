import { useState } from 'react';
import { Button, Dialog, DialogContent, DialogDescription, DialogTitle } from '@djangocfg/ui-core/components';
import { Download, FileText, Image as ImageIcon, Loader2, Paperclip } from 'lucide-react';
import { attachmentKind, attachmentProblemWords, type AttachmentStatus, type ThreadAttachment } from './model';

/**
 * A message's files (conversation-files U1, U2, U5). Each chip says what a click does: an image opens in place, a PDF
 * opens in a new tab, anything else downloads. The host supplies the file status and opens the attachment.
 */
export function AttachmentList({ messageId, files, status = {}, onOpen }: Readonly<{
  messageId: string; files: readonly ThreadAttachment[]; status?: Readonly<Record<string, AttachmentStatus>>;
  onOpen?: (messageId: string, attachmentId: string) => void;
}>) {
  const problems = files.flatMap((file) => {
    const state = status[file.id];
    return state?.state === 'problem' ? [{ file, words: attachmentProblemWords[state.problem] }] : [];
  });
  return (
    <div className="mt-3 grid gap-1.5">
      <ul className="flex flex-wrap gap-2" aria-label="Attachments">
        {files.map((file) => {
          const kind = attachmentKind(file);
          const busy = status[file.id]?.state === 'busy';
          const verb = kind === 'image' ? 'Open' : kind === 'pdf' ? 'Open in a new tab' : 'Download';
          const Icon = busy ? Loader2 : kind === 'image' ? ImageIcon : kind === 'pdf' ? FileText : onOpen ? Download : Paperclip;
          return (
            <li key={file.id}>
              <Button
                variant="outline"
                size="sm"
                elevated={false}
                disabled={!onOpen}
                aria-busy={busy || undefined}
                onClick={onOpen && !busy ? () => onOpen(messageId, file.id) : undefined}
                className="disabled:opacity-100"
              >
                <Icon aria-hidden className={busy ? 'animate-spin' : undefined} />
                {onOpen ? <span className="sr-only">{verb} </span> : null}
                <span>{file.name}</span>
                <span className="text-muted-foreground">{file.size}</span>
              </Button>
            </li>
          );
        })}
      </ul>
      {problems.map(({ file, words }) => (
        <p key={file.id} role="status" className="text-sm text-muted-foreground">{file.name}: {words}</p>
      ))}
    </div>
  );
}

type Preview = Readonly<{ src: string; name: string }>;

// An image request cannot tell us why the files service refused it or the browser could not decode it.
function PreviewImage({ preview, onRetry }: { preview: Preview; onRetry?: () => void }) {
  const [failed, setFailed] = useState(false);
  if (failed) return (
    <div className="grid justify-items-start gap-3">
      <p role="status" className="text-sm">Couldn’t display this image.</p>
      {onRetry && <Button type="button" variant="outline" onClick={onRetry}>Try again</Button>}
    </div>
  );
  return <img src={preview.src} alt={preview.name} referrerPolicy="no-referrer" onError={() => setFailed(true)}
    className="mx-auto max-h-[75dvh] w-auto rounded-md object-contain" />;
}

/** Retry asks the host for another link. The image URL may have already been consumed. */
export function ImagePreview({ preview, onClose, onDownload, onRetry }: Readonly<{
  preview: Preview | null; onClose: () => void; onDownload?: () => void; onRetry?: () => void;
}>) {
  return (
    <Dialog open={preview !== null} onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent className="grid max-h-[92dvh] max-w-[min(92vw,1100px)] gap-3 p-4">
        <DialogTitle className="truncate pr-8 text-sm font-semibold">{preview?.name ?? ''}</DialogTitle>
        <DialogDescription className="sr-only">Image attached to the message</DialogDescription>
        {preview ? <PreviewImage key={preview.src} preview={preview} onRetry={onRetry} /> : null}
        {onDownload ? (
          <div className="flex justify-end"><Button variant="outline" size="sm" onClick={onDownload}><Download aria-hidden />Download</Button></div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
