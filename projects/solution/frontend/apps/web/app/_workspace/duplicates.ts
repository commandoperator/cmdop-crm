import { useEffect, useRef, useState } from 'react';
import type { MergePreview, MergeReviewState, PeopleBookProps, PersonDetail } from '@reforms-crm/ui';
import { crmDirectoryDuplicates, crmDirectoryMerge, crmDirectoryMergeReview, crmDirectoryMergeUndo } from '../_lib/api/generated/endpoints/crm/crm';
import type { MergeReview } from '../_lib/api/generated/models/mergeReview.zod';
import type { PersonDuplicates } from '../_lib/api/generated/models/personDuplicates.zod';

const strict = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const statusOf = (error: unknown) => (error instanceof Error && 'statusCode' in error ? error.statusCode : null);
const day = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
const many = (n: number, one: string, more: string) => `${n} ${n === 1 ? one : more}`;
const words = { email: 'the same email', phone: 'the same phone', name: 'the same name' } as const;
const blocks = {
  none: undefined, not_allowed: 'you may not merge people here.', other_project: 'the other person is also in a project you may not change.',
  do_not_contact: 'they asked not to be contacted, and the one who stays did not. Mark the one who stays first.',
} as const;

/** The review in words: every field side by side with what stays, and what moves. */
export function previewOf(review: MergeReview, open: string): MergePreview {
  const { survivor, merged } = review;
  // Two people of one name would read the same in every heading and button.
  const called = (side: MergeReview['survivor']) => survivor.name.toLowerCase() !== merged.name.toLowerCase() ? side.name
    : `${side.name} (${side.id === open ? 'this card' : 'the other card'})`;
  const both = (left: readonly string[], right: readonly string[]) => [...new Map([...left, ...right].map(x => [x.toLowerCase(), x])).values()].join(', ');
  const rows = ([['Email', 'emails'], ['Phone', 'phones'], ['Companies', 'companies']] as const).map(([label, key]) => ({
    label, survivor: survivor[key].join(', '), merged: merged[key].join(', '), after: both(survivor[key], merged[key]) }));
  const asked = (yes: boolean) => (yes ? 'Asked not to' : '');
  return {
    survivor: { id: survivor.id, name: called(survivor) }, merged: { id: merged.id, name: called(merged) },
    fields: [{ label: 'Name', survivor: survivor.name, merged: merged.name, after: survivor.name }, ...rows,
      ...(survivor.doNotContact || merged.doNotContact ? [{ label: 'Contact', survivor: asked(survivor.doNotContact), merged: asked(merged.doNotContact), after: asked(true) }] : [])],
    moves: [review.deals && many(review.deals, 'deal', 'deals'), review.leads && many(review.leads, 'lead', 'leads'), review.notes && many(review.notes, 'note', 'notes'),
      merged.doNotContact && '“do not contact”, which nobody can then take back by hand',
      review.otherProjects && `their place in ${many(review.otherProjects, 'other project', 'other projects')}`].filter((x): x is string => Boolean(x)),
    blocked: blocks[review.blocked],
  };
}

type Shown = { at: string; page: PersonDuplicates };
type Review = { at: string; state: MergeReviewState };
type Result = Pick<PeopleBookProps, 'onReviewDuplicate' | 'mergeReview' | 'onMerge' | 'onSwapMerge' | 'onCloseMerge' | 'onUndoMerge'> & Pick<PersonDetail, 'duplicates' | 'merges'>;

/** Possible duplicates of the open person, the review of one, the merge and its undo. `changed` opens the person who stays and reads everything again. */
export function useDuplicates(tenant: string, project: string, contact: string | null, changed: (survivor: string) => void): Result {
  const [shown, setShown] = useState<Shown | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [attempt, setAttempt] = useState(0);
  const busy = useRef(false);
  const open = useRef(contact);
  open.current = contact;
  useEffect(() => {
    setReview(null);
    if (!contact) return setShown(null);
    const active = new AbortController();
    crmDirectoryDuplicates(tenant, project, contact, { ...strict, signal: active.signal })
      .then(page => { if (!active.signal.aborted) setShown({ at: contact, page }); })
      // A help beside the card: without it the card works as before.
      .catch(() => { if (!active.signal.aborted) setShown(null); });
    return () => active.abort();
  }, [tenant, project, contact, attempt]);
  if (!contact || shown?.at !== contact) return {};
  const at = contact, { page } = shown;
  const state = review?.at === at ? review.state : undefined;
  const preview = state && 'preview' in state ? state.preview : undefined;

  async function read(survivor: string, merged: string) {
    setReview({ at, state: { state: 'loading' } });
    try {
      const found = await crmDirectoryMergeReview(tenant, project, survivor, merged, strict);
      if (open.current === at) setReview({ at, state: { state: 'ready', preview: previewOf(found, at) } });
    } catch {
      if (open.current === at) setReview({ at, state: { state: 'failed', message: 'both people could not be read. Try again.' } });
    }
  }
  async function merge(both: MergePreview) {
    if (busy.current) return;
    busy.current = true;
    setReview({ at, state: { state: 'pending', preview: both } });
    try {
      const done = await crmDirectoryMerge(tenant, project, both.survivor.id, both.merged.id, { commandId: crypto.randomUUID() }, strict);
      if (done.survivorId !== both.survivor.id || done.undone) throw new Error('Another merge was answered');
      if (open.current !== at) return;
      setReview(null);
      setAttempt(n => n + 1);
      changed(both.survivor.id);
    } catch (error) {
      const code = statusOf(error);
      if (open.current === at) setReview({ at, state: { state: 'failed', preview: both, message: code === 409 ? 'something changed meanwhile. Open the review again.'
        : code === 422 ? 'the other person asked not to be contacted. Mark the one who stays first.' : code === 403 ? 'you may not merge these two.'
        : 'we do not know if it was saved. Open the card again.' } });
    } finally { busy.current = false; }
  }
  async function undo(id: string) {
    const row = page.merges.find(x => String(x.id) === id);
    if (!row || busy.current) return;
    busy.current = true;
    try {
      await crmDirectoryMergeUndo(tenant, project, at, row.mergedId, { undo: true }, strict);
      if (open.current === at) changed(at);
    } catch { /* The list read again below says what holds now. */ }
    finally { busy.current = false; if (open.current === at) setAttempt(n => n + 1); }
  }
  // Only the last merge of a pair can be taken apart.
  const last = new Map([...page.merges].reverse().map(row => [row.mergedId, row.id]));
  return {
    duplicates: page.people.map(row => ({ id: row.id, name: row.name, shared: [...new Set(row.shared.map(x => words[x.kind]))].join(', ') })),
    merges: page.merges.filter(row => row.undo !== 'undone').map(row => ({ id: String(row.id), text: `Merged ${row.mergedName} into this person`, when: day.format(new Date(row.at)),
      undo: row.undo === 'ready' && last.get(row.mergedId) === row.id ? 'ready' as const : { blocked: row.undo === 'not_allowed' ? 'it also reached a project you may not change.' : 'something it moved has changed since.' } })),
    onReviewDuplicate: page.mayMerge ? id => void read(at, id) : undefined,
    mergeReview: state,
    onMerge: preview && !preview.blocked ? both => void merge(both) : undefined,
    onSwapMerge: preview ? () => void read(preview.merged.id, preview.survivor.id) : undefined,
    onCloseMerge: state ? () => setReview(null) : undefined,
    onUndoMerge: page.mayMerge ? id => void undo(id) : undefined,
  };
}
