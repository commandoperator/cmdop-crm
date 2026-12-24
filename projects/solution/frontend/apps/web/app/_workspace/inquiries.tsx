'use client';

import { useEffect, useState } from 'react';
import { Button, Link, Sheet, SheetContent, SheetTitle } from '@djangocfg/ui-core';
import { ReplyReviewSession } from '@reforms-crm/ui';
import { draftFromSelectedRead } from '../../../../profiles/workspace-desk.ts';
import {
  crmSelectedInquiryContact, crmSelectedInquiryDraft, crmWorkspaceInboxInquiries,
} from '../_lib/api/generated/endpoints/crm/crm';
import { replyReviewClient } from './reply-review-client';
import { crmPaths } from '../_lib/routes.ts';

type Queue = Awaited<ReturnType<typeof crmWorkspaceInboxInquiries>>;
type ContactRead = Awaited<ReturnType<typeof crmSelectedInquiryContact>>;
type Result<T> = { state: 'loading' | 'error' } | { state: 'ready'; data: T };

export function queueHref(projectId: string, after?: string, sourceId?: string) {
  return sourceId ? crmPaths.inquiry(projectId, sourceId, after) : crmPaths.inbox(projectId, after);
}

const observationLabels = {
  complete: 'Complete observation',
  incomplete: 'Incomplete observation',
  stale: 'Outdated observation',
} satisfies Record<Queue['inquiries'][number]['observation'], string>;

export function InquiryList({ tenantId, projectId, viewerId, after }: {
  tenantId: string; projectId: string; viewerId: string; after?: string;
}) {
  const [result, setResult] = useState<Result<Queue>>({ state: 'loading' });
  useEffect(() => {
    const active = new AbortController();
    void crmWorkspaceInboxInquiries(tenantId, projectId, after ? { after } : undefined, {
      signal: active.signal, validation: 'strict', expectedStatus: 200, cache: 'no-store',
    }).then(data => {
      if (active.signal.aborted) return;
      const valid = data.tenantId === tenantId && data.projectId === projectId && data.viewerId === viewerId;
      setResult(valid ? { state: 'ready', data } : { state: 'error' });
    }).catch(() => { if (!active.signal.aborted) setResult({ state: 'error' }); });
    return () => active.abort();
  }, [tenantId, projectId, viewerId, after]);

  if (result.state === 'loading') return <p role="status">Loading inquiries…</p>;
  if (result.state !== 'ready') return <p role="status">Inquiries unavailable.</p>;
  const { inquiries, nextCursor } = result.data;
  return (
    <>
      {inquiries.length ? (
        <ul aria-label="Inquiries" className="space-y-2">
          {inquiries.map(({ sourceId, observation }) => (
            <li key={sourceId}>
              <Link prefetch={false} href={queueHref(projectId, after, sourceId)} className="block rounded-md border p-3 focus-visible:outline-2">
                <span className="block">{observationLabels[observation]}</span>
                <small className="block break-all text-muted-foreground">{sourceId}</small>
              </Link>
            </li>
          ))}
        </ul>
      ) : <p role="status">No inquiries on this page.</p>}
      {(after || nextCursor) && (
        <nav aria-label="Inquiry pages" className="flex justify-center gap-3 py-3">
          {after && <Link prefetch={false} className="inline-flex min-h-11 items-center rounded-md border px-4"
            href={queueHref(projectId)}>First page</Link>}
          {nextCursor && <Link prefetch={false} className="inline-flex min-h-11 items-center rounded-md border px-4"
            href={queueHref(projectId, nextCursor)}>Next page</Link>}
        </nav>
      )}
    </>
  );
}

type InquiryScope = { tenantId: string; projectId: string; sourceId: string; draftPin: { current: string } };

export function InquiryContact({ tenantId, projectId, sourceId, draftPin }: InquiryScope) {
  const [result, setResult] = useState<Result<ContactRead>>({ state: 'loading' });
  useEffect(() => {
    const active = new AbortController();
    void crmSelectedInquiryContact(tenantId, projectId, sourceId, {
      signal: active.signal, validation: 'strict', expectedStatus: 200, cache: 'no-store',
    }).then(data => {
      if (!active.signal.aborted) setResult(data.sourceId === sourceId ? { state: 'ready', data } : { state: 'error' });
    }).catch(() => { if (!active.signal.aborted) setResult({ state: 'error' }); });
    return () => active.abort();
  }, [tenantId, projectId, sourceId]);

  if (result.state === 'loading') return <p role="status">Loading inquiry…</p>;
  if (result.state !== 'ready') return <p role="status">Inquiry unavailable.</p>;
  return (
    <>
      <p className="break-all">{sourceId}</p>
      <h2>Linked contact</h2>
      {result.data.state === 'ready'
        ? <p className="[overflow-wrap:anywhere]">{result.data.contact.name}</p>
        : <p role="status">Linked contact unavailable.</p>}
      <InquiryDraft draftPin={draftPin} tenantId={tenantId} projectId={projectId} sourceId={sourceId} />
    </>
  );
}

type DraftState =
  | { state: 'loading' | 'unavailable' }
  | { state: 'ready'; revisionId: string; text: string }
  | { state: 'withheld' };

/**
 * The exact saved reply. The first ready read pins its revision; every later read (focus, page restore) asks for that
 * revision only, and a newer revision withholds the old text instead of swapping it under the reader.
 */
function InquiryDraft({ tenantId, projectId, sourceId, draftPin }: InquiryScope) {
  const [openCurrent, setOpenCurrent] = useState(false);
  const [draft, setDraft] = useState<DraftState>({ state: 'loading' });
  const [reviewing, setReviewing] = useState(false);
  useEffect(() => {
    // ProjectInbox owns focus and history refreshes. Each granted mount makes exactly one read.
    const controller = new AbortController();
    const { signal } = controller;
    const pinned = draftPin.current;
    const readDraft = draftFromSelectedRead((tenant, project, source, params, options) =>
      crmSelectedInquiryDraft(tenant, project, source, params, { ...options, signal }));
    const entry = { tenantId, projectId, sourceId, viewId: 'inbox', viewerId: '', accessRevision: '', draftRevisionId: pinned };
    void readDraft(entry).then(read => {
      if (signal.aborted) return;
      if (read) {
        draftPin.current = read.revisionId;
        setDraft({ state: 'ready', revisionId: read.revisionId, text: read.text });
      } else setDraft({ state: pinned ? 'withheld' : 'unavailable' });
    }).catch(() => { if (!signal.aborted) setDraft({ state: 'unavailable' }); });
    return () => controller.abort();
  }, [tenantId, projectId, sourceId, draftPin, openCurrent]);

  return (
    <section aria-labelledby="draft-title">
      <h2 id="draft-title">Saved reply</h2>
      {draft.state === 'loading' && <p role="status">Loading the saved reply…</p>}
      {draft.state === 'unavailable' && <p role="status">No saved reply is available.</p>}
      {draft.state === 'ready' && <>
        <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{draft.text}</p>
        <small className="block break-all text-muted-foreground">Revision {draft.revisionId}</small>
        <Button type="button" className="mt-3 min-h-11"
          onClick={() => setReviewing(true)}>Review draft</Button>
        <Sheet open={reviewing} onOpenChange={setReviewing}>
          <SheetContent className="w-full overflow-y-auto sm:max-w-[600px]">
            <SheetTitle className="sr-only">Reply review</SheetTitle>
            {/* A fresh session per opening: a new request ID and a new 60-second ticket. */}
            {reviewing && <ReplyReviewSession scope="Email" target={{ tenantId, projectId, sourceId }}
              revisionId={draft.revisionId} client={replyReviewClient}
              onBack={() => setReviewing(false)} onNext={() => setReviewing(false)} />}
          </SheetContent>
        </Sheet>
      </>}
      {draft.state === 'withheld' && <>
        <p role="status">This revision is no longer available.</p>
        <Button variant="outline" type="button" className="min-h-11 rounded-md border px-4"
          onClick={() => { draftPin.current = ''; setDraft({ state: 'loading' }); setOpenCurrent(true); }}>Open the current draft</Button>
      </>}
    </section>
  );
}
