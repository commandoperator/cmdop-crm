/**
 * conversation-files U2 (host side): open one attachment through the gateway's byte route. A link cannot carry the
 * bearer, so the bytes are fetched here and handed to the browser as an object URL whose type WE set: an image shows in
 * place, a PDF opens in a new tab as `application/pdf`, anything else downloads as `application/octet-stream`, so no
 * file the sender made ever runs as a page of our origin (the route's CSP does not travel with a blob).
 * Framework-free, so node tests run it with a fake fetch.
 */
// The pure model, by path: node tests load it without the package's React parts.
import { attachmentKind, type AttachmentProblem, type ThreadAttachment } from '../../../../packages/conversations/src/model.ts';

export type OpenOutcome =
  | Readonly<{ kind: 'preview'; src: string; name: string }>
  /** A tab or a download got the bytes; the host revokes `src` after a while (a minute is plenty). */
  | Readonly<{ kind: 'opened'; src: string }>
  | Readonly<{ kind: 'problem'; problem: AttachmentProblem }>
  | Readonly<{ kind: 'signin' }>;

export type OpenDeps = Readonly<{
  fetch: typeof fetch;
  createUrl: (blob: Blob) => string;
  /** Opens a URL in a new tab; false when the browser blocked it. */
  openTab: (url: string) => boolean;
  /** Saves a URL under a name (an `<a download>` click). */
  save: (url: string, name: string) => void;
  /** Bytes above this are not fetched for a preview (the gateway caps too). */
  maxBytes?: number;
}>;

export function problemFor(status: number): AttachmentProblem | 'signin' {
  if (status === 401) return 'signin';
  if (status === 403) return 'denied';
  if (status === 404 || status === 410) return 'gone';
  if (status === 413) return 'too-large';
  return 'busy';
}

/** A file name safe to offer for saving: no path, no control characters, never empty. */
export function saveName(name: string): string {
  const clean = name.replace(/[\u0000-\u001f\u007f/\\]/g, '').replace(/^\.+/, '').trim().slice(0, 180);
  return clean || 'attachment';
}

export async function openAttachment(file: ThreadAttachment, url: string, bearer: string, deps: OpenDeps): Promise<OpenOutcome> {
  let response: Response;
  try {
    response = await deps.fetch(url, { headers: { Authorization: `Bearer ${bearer}` }, cache: 'no-store', credentials: 'omit', redirect: 'error' });
  } catch {
    return { kind: 'problem', problem: 'busy' };
  }
  if (response.status !== 200) {
    const problem = problemFor(response.status);
    return problem === 'signin' ? { kind: 'signin' } : { kind: 'problem', problem };
  }
  let bytes: ArrayBuffer;
  try {
    bytes = await response.arrayBuffer();
  } catch {
    return { kind: 'problem', problem: 'too-large' };
  }
  if (deps.maxBytes !== undefined && bytes.byteLength > deps.maxBytes) return { kind: 'problem', problem: 'too-large' };
  const kind = attachmentKind(file);
  const type = kind === 'image' ? file.type! : kind === 'pdf' ? 'application/pdf' : 'application/octet-stream';
  const src = deps.createUrl(new Blob([bytes], { type }));
  if (kind === 'image') return { kind: 'preview', src, name: file.name };
  if (!(kind === 'pdf' && deps.openTab(src))) deps.save(src, saveName(file.name));
  return { kind: 'opened', src };
}

/**
 * Open one file through a one-use link on the separate files origin. No
 * bytes pass through our origin and no bearer leaves it: an image shows in place from the link (the files origin
 * serves it sandboxed), a PDF opens in the tab the host opened on the click, anything else downloads from the link.
 */
export type LinkDeps = Readonly<{
  /** Ends when the selected conversation changes or closes. */
  signal?: AbortSignal;
  /** POSTs the ref; resolves to the link or to the status the gateway answered. */
  getLink: () => Promise<Readonly<{ status: number; url?: string }>>;
  /** Sends the tab opened on the click to the URL; false when there is none (the browser blocked it). */
  openTab: (url: string) => boolean;
  save: (url: string, name: string) => void;
}>;

export async function openByLink(file: ThreadAttachment, deps: LinkDeps): Promise<OpenOutcome> {
  let answer: Readonly<{ status: number; url?: string }>;
  try {
    deps.signal?.throwIfAborted();
    answer = await deps.getLink();
    // Never hand even a successfully issued link to another conversation.
    deps.signal?.throwIfAborted();
  } catch {
    return { kind: 'problem', problem: 'busy' };
  }
  if (answer.status !== 200 || !answer.url) {
    const problem = problemFor(answer.status === 200 ? 503 : answer.status);
    return problem === 'signin' ? { kind: 'signin' } : { kind: 'problem', problem };
  }
  const kind = attachmentKind(file);
  if (kind === 'image') return { kind: 'preview', src: answer.url, name: file.name };
  if (!deps.openTab(answer.url)) deps.save(answer.url, saveName(file.name));
  return { kind: 'opened', src: answer.url };
}
