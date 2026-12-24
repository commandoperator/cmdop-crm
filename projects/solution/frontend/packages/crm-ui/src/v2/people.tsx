import { ContactChannels, type ContactChannelState } from './contact-channels';
import { Notes, type NotesState } from './notes';
import { useEffect, useId, useRef, useState } from 'react';
import { Badge, Button, Input } from '@djangocfg/ui-core/components';
import { ConversationLabel, type ConversationLink, LineButton, MoreButton, RowButton, SearchField, usePageTurn } from './controls';
import { Monogram, V2Shell, initialsOf, useV2Labels, type MailQueue, type V2PhoneView, PhoneBack } from './shell';
import { ToolbarTitle } from '@djangocfg/ui-core/components';

// CRM V2 People: the rhythm of Apple Contacts inside the Mail shell. No photos; synthetic data in stories.

export type PeopleRow = Readonly<{
  id: string;
  name: string;
  /** Company or role. */
  line?: string;
  /** Host text of the last message either way, e.g. "10:24" or "Mon". */
  last?: string;
  /** The newest message is theirs and unanswered. */
  owed?: boolean;
}>;

type MoreState = 'loading' | 'failed';

export type PeopleListState =
  | { state: 'ready'; rows: readonly PeopleRow[] }
  | { state: 'loading' | 'unavailable' | 'denied' };

export type PersonDetail = Readonly<{
  id: string;
  name: string;
  line?: string;
  fields: readonly { label: string; value: string }[];
  /** Absent when the host has no such read; the section is then not drawn. */
  conversations?: readonly (ConversationLink & { time: string; status: Exclude<MailQueue, 'all'> | null })[];
  deals?: readonly { id: string; name: string; stage: string }[];
  /** Linked records, e.g. a contact's companies or a company's people. */
  related?: Readonly<{ title: string; items: readonly { id: string; name: string }[]; hasMore?: boolean; moreState?: MoreState }>;
  /** People who share an email or phone with this one; absent: no such read. */
  duplicates?: readonly Readonly<{ id: string; name: string; shared: string }>[];
  /** Merges into this person, newest first, each with its undo: possible, done, or why not. */
  merges?: readonly Readonly<{ id: string; text: string; when: string; undo: 'ready' | 'undone' | Readonly<{ blocked: string }> }>[];
}>;

/**
 * What a merge of two people would do, from the host: every field side by side with what it is after, and what
 * moves to the survivor. Nothing is deleted: a value the survivor already has is kept on the merged person, switched
 * off. `blocked`: why the merge cannot run yet (e.g. a do-not-contact block, a missing grant), in plain words.
 */
export type MergePreview = Readonly<{
  survivor: Readonly<{ id: string; name: string }>;
  merged: Readonly<{ id: string; name: string }>;
  fields: readonly Readonly<{ label: string; survivor: string; merged: string; after: string }>[];
  moves: readonly string[];
  blocked?: string;
}>;

export type MergeReviewState =
  | Readonly<{ state: 'loading' }>
  | Readonly<{ state: 'ready' | 'pending'; preview: MergePreview }>
  | Readonly<{ state: 'failed'; preview?: MergePreview; message: string }>;

export type PersonDetailState =
  | { state: 'ready'; person: PersonDetail }
  | { state: 'empty' | 'loading' | 'unavailable' | 'denied' };

export type LinkingState = Readonly<{
  /** What the last search found; absent before one. */
  found?: Readonly<{ text: string; rows: readonly { id: string; name: string }[]; more?: boolean }>;
  pending?: boolean;
  message?: string;
  onFind: (text: string) => void;
  onLink: (id: string) => void;
  /** Make a record with this name and link it. Absent: the viewer may not add records. */
  onCreate?: (name: string) => void;
  onUnlink: (id: string) => void;
  /** The link just taken off. */
  unlinked?: Readonly<{ name: string; onUndo: () => void }>;
}>;

export type PeopleBookProps = {
  list: PeopleListState;
  selectedId?: string | null;
  /** Restore keyboard position once after a deliberate return to the list. */
  returnToId?: string;
  detail: PersonDetailState;
  phoneView?: V2PhoneView;
  /** Contacts / Companies, when the host offers both. */
  kinds?: readonly { value: string; label: string }[];
  kind?: string;
  /** The search the list shows; a new one is sent on Enter. */
  search?: string;
  onSearch?: (text: string) => void;
  hasMore?: boolean;
  moreState?: MoreState;
  onRetry?: () => void;
  onMore?: () => void;
  onMoreRelated?: () => void;
  onOpenRelated?: (id: string) => void;
  onSelect?: (id: string) => void;
  onBack?: () => void;
  /** Take the open record out of this project; it can come back (`removed`). Absent: the viewer may not. */
  remove?: Readonly<{ onRemove: () => void; state?: 'removing' | 'failed' | 'in-deal' | 'marked' }>;
  /** Correct the name of the open record. Resolves true when it is saved. Absent: the viewer may not. */
  rename?: Readonly<{ onRename: (name: string) => Promise<boolean>; pending?: boolean; message?: string }>;
  /** Add a record of the shown kind by its name. Resolves true when it is saved. Absent: the viewer may not. */
  create?: Readonly<{ onCreate: (name: string) => Promise<boolean>; pending?: boolean; message?: string }>;
  /** Link the open record to one of the other kind, or take a link off. Absent: the viewer may not. */
  linking?: LinkingState;
  /** The record just taken out, with its Undo, above the list. */
  removed?: Readonly<{ name: string; state: 'removed' | 'restoring' | 'not-restored'; onUndo: () => void }>;
  /** Saved contact details are a separate read. Companies have no such action. */
  channels?: ContactChannelState;
  /** Absent: the host has none, or the viewer may not read them. */
  notes?: NotesState;
  /** The directory can request a bounded sender lookup independently of the contact record. */
  recentMail?: { state: 'idle' | 'loading' | 'denied' | 'failed'; load: () => void; hide?: () => void }
    | { state: 'ready'; truncated: boolean; latest?: { iso: string; label: string }; load?: () => void; hide?: () => void };
  onOpenConversation?: (id: string) => void;
  onOpenDeal?: (id: string) => void;
  /** Open the merge review of the selected person and one possible duplicate. Without it duplicates only show. */
  onReviewDuplicate?: (id: string) => void;
  /** The open merge review; the host opens and closes it. */
  mergeReview?: MergeReviewState;
  onMerge?: (preview: MergePreview) => void;
  /** Keep the other person instead: the host reads the preview the other way round. */
  onSwapMerge?: () => void;
  onCloseMerge?: () => void;
  onUndoMerge?: (id: string) => void;
};

function groups(rows: readonly PeopleRow[]): [string, PeopleRow[]][] {
  const out = new Map<string, PeopleRow[]>();
  for (const row of rows) {
    // Any alphabet has its letters; an accent does not make another one ("Émile" is under E), as in the server's order.
    const letter = (row.name.trim().normalize('NFD')[0] ?? '').toUpperCase();
    const key = /\p{L}/u.test(letter) ? letter : '#';
    out.set(key, [...(out.get(key) ?? []), row]);
  }
  return [...out.entries()];
}

export function PeopleBook(props: PeopleBookProps) {
  const labels = useV2Labels();
  const companies = props.kind === 'company';
  const noResults = props.search ? (companies ? 'No matching companies.' : 'No matching contacts.')
    : (companies ? 'No companies yet.' : 'No people yet.');
  const { list, selectedId = null, detail, phoneView = 'list', returnToId } = props;
  const reader = useRef<HTMLElement>(null);
  const returnRow = useRef<HTMLButtonElement>(null);
  const turn = usePageTurn(list.state === 'ready' ? list.rows : [], props.hasMore, props.moreState);
  useEffect(() => {
    const button = returnRow.current;
    if (!returnToId || !button) return;
    // Leave focus alone if the user started a search during the read.
    if (document.activeElement !== document.body && !reader.current?.contains(document.activeElement)) return;
    button.focus({ preventScroll: true });
    button.scrollIntoView({ block: 'nearest' });
  }, [returnToId]);
  return (
    <V2Shell
      layout="records"
      phoneView={phoneView}
    >
      <section className="v2-list v2-pane" aria-label={labels.sections.people}>
        <header className="v2-list-head v2-records-head">
          <PhoneBack onBack={props.onBack} label={labels.menu} />
          <ToolbarTitle title={props.kinds?.find((item) => item.value === (props.kind ?? props.kinds![0]!.value))?.label ?? labels.sections.people}
            subtitle={list.state === 'ready' ? `${list.rows.length} ${list.rows.length === 1 ? 'entry' : 'entries'}` : undefined} />
          {list.state !== 'denied' && <SearchField search={props.search ?? ''} onSearch={props.onSearch} label={companies ? 'Search companies' : 'Search people'} />}
        </header>
        {props.create && list.state !== 'denied' ? <NewRecord key={props.kind} create={props.create} company={companies} /> : null}
        {props.removed ? (
          <div className="v2-undo" role="status">
            <span>{props.removed.state === 'not-restored' ? `${props.removed.name} could not be brought back.` : `${props.removed.name} was removed.`}</span>
            <Button variant="outline" size="sm" disabled={props.removed.state === 'restoring'} onClick={props.removed.onUndo}>
              {props.removed.state === 'restoring' ? 'Bringing back…' : props.removed.state === 'not-restored' ? 'Try again' : 'Undo'}
            </Button>
          </div>
        ) : null}
        {list.state === 'ready' ? (
          list.rows.length === 0 ? <p className="v2-list-note" role="status">{noResults}</p> : (
            <div className="v2-rows v2-pane-scroll">
              {groups(list.rows).map(([letter, rows]) => (
                <section key={letter} className="v2-group" aria-label={letter}>
                  <h2 className="v2-group-head">{letter}</h2>
                  <ul>
                    {rows.map((row) => (
                      <li key={row.id}>
                        <RowButton buttonRef={row.id === turn.targetId ? turn.target : row.id === returnToId ? returnRow : undefined}
                          selected={row.id === selectedId} onClick={() => props.onSelect?.(row.id)}>
                          <span className="v2-row-top">
                            <strong>{row.name}</strong>
                            {row.last ? <time>{row.last}</time> : null}
                          </span>
                          {row.line ? <span className="v2-row-preview">{row.line}</span> : null}
                          {row.owed ? <Badge variant="secondary" className="v2-tag mt-1 w-fit">Needs reply</Badge> : null}
                        </RowButton>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
              {props.hasMore && props.onMore ? (
                <MoreButton pending={props.moreState === 'loading'} onClick={() => turn.load(props.onMore!)}>
                  {props.moreState === 'failed' ? (companies ? 'Retry more companies' : 'Retry more contacts') : 'Show more'}
                </MoreButton>
              ) : null}
            </div>
          )
        ) : (
          <p className="v2-list-note" role="status">
            <span>{{ loading: 'Loading people…', unavailable: 'People are unavailable right now.', denied: 'You do not have access to People.' }[list.state]}</span>
            {list.state !== 'loading' && props.onRetry && <MoreButton onClick={props.onRetry}>Retry</MoreButton>}
          </p>
        )}
      </section>

      <article ref={reader} className="v2-reader v2-person" aria-label="Person">
        <div className="v2-toolbar v2-toolbar-plain">
          <PhoneBack onBack={props.onBack} label={labels.sections.people} />
        </div>
        {detail.state === 'ready' ? <PersonPage {...props} person={detail.person} /> : (
          <p className="v2-reader-note" role="status">
            <span>
              <span>{{
                empty: companies ? 'No company selected' : 'No one selected',
                loading: 'Loading…',
                unavailable: companies ? 'This company cannot be read right now.' : 'This person cannot be read right now.',
                denied: companies ? 'You do not have access to this company.' : 'You do not have access to this person.',
              }[detail.state]}</span>
              {detail.state === 'unavailable' && props.onRetry && <MoreButton onClick={props.onRetry}>Retry</MoreButton>}
            </span>
          </p>
        )}
      </article>
    </V2Shell>
  );
}

/** Two people side by side, what each field is after the merge, what moves; nothing runs before the confirm. */
function MergeReview({ review, onMerge, onSwapMerge, onCloseMerge }: { review: MergeReviewState } & Pick<PeopleBookProps, 'onMerge' | 'onSwapMerge' | 'onCloseMerge'>) {
  if (review.state === 'loading') return <section className="v2-block" aria-label="Merge review"><p className="v2-quiet" role="status">Reading both people…</p></section>;
  const preview = 'preview' in review ? review.preview : undefined;
  const pending = review.state === 'pending';
  return (
    <section className="v2-block v2-move v2-merge" aria-label="Merge review">
      <h3>{preview ? `Merge ${preview.merged.name} into ${preview.survivor.name}` : 'Merge review'}</h3>
      {preview ? (
        <>
          <table className="v2-compare">
            <caption className="sr-only">Both people and the result</caption>
            <thead><tr><th scope="col">Field</th><th scope="col">{preview.survivor.name}</th><th scope="col">{preview.merged.name}</th><th scope="col">After</th></tr></thead>
            <tbody>
              {preview.fields.map((field) => (
                <tr key={field.label}>
                  <th scope="row">{field.label}</th>
                  <td><span aria-hidden>{preview.survivor.name}</span>{field.survivor || '—'}</td>
                  <td><span aria-hidden>{preview.merged.name}</span>{field.merged || '—'}</td>
                  <td><span aria-hidden>After</span>{field.after || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {preview.moves.length > 0 ? (
            <>
              <p className="m-0">Moves to {preview.survivor.name}:</p>
              <ul className="v2-merge-moves">{preview.moves.map((move) => <li key={move}>{move}</li>)}</ul>
            </>
          ) : null}
          <p className="v2-quiet">Nothing is deleted. A merge can be undone while nothing it moved has changed since.</p>
          {preview.blocked ? <p className="text-destructive">Cannot merge yet: {preview.blocked}</p> : null}
        </>
      ) : null}
      {review.state === 'failed' ? <p role="alert" className="text-destructive">Not merged: {review.message}</p> : null}
      <div className="v2-move-actions">
        {preview && onMerge ? (
          <Button disabled={pending || Boolean(preview.blocked)} onClick={() => onMerge(preview)}>
            {pending ? 'Merging…' : `Merge into ${preview.survivor.name}`}
          </Button>
        ) : null}
        {preview && onSwapMerge ? <Button variant="outline" disabled={pending} onClick={onSwapMerge}>Keep {preview.merged.name} instead</Button> : null}
        {onCloseMerge ? <Button variant="ghost" disabled={pending} onClick={onCloseMerge}>Cancel</Button> : null}
      </div>
    </section>
  );
}

function NewRecord({ create, company }: { create: NonNullable<PeopleBookProps['create']>; company: boolean }) {
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const word = company ? 'company' : 'person';
  if (draft === null) return <div className="px-4"><Button variant="link" size="sm" className="min-h-11 px-0" onClick={() => setDraft('')}>New {word}</Button></div>;
  const name = draft.trim();
  return (
    <form className="flex flex-wrap items-center gap-2 px-4 py-2" aria-label={`New ${word}`} onSubmit={(event) => {
      event.preventDefault();
      if (name) void create.onCreate(name).then(saved => { if (saved) setDraft(null); });
    }}>
      <Input autoFocus aria-label={company ? 'Name of the company' : 'Name of the person'} placeholder="Name" value={draft} maxLength={255} autoComplete="off" className="basis-full"
        aria-describedby={create.message ? id : undefined} onChange={(event) => setDraft(event.target.value)} />
      <Button type="submit" size="sm" className="[@media(max-width:760px)]:min-h-11" disabled={!name || create.pending}>{create.pending ? 'Saving…' : 'Add'}</Button>
      <Button type="button" size="sm" variant="ghost" className="[@media(max-width:760px)]:min-h-11" disabled={create.pending} onClick={() => setDraft(null)}>Cancel</Button>
      {create.message ? <p id={id} role="alert" className="m-0 basis-full">{create.message}</p> : null}
    </form>
  );
}

/** Find a record of the other kind by name and link it; a new one can be made from the same words. */
function LinkRecord({ linking, company }: { linking: LinkingState; company: boolean }) {
  const [open, setOpen] = useState(false);
  const word = company ? 'company' : 'person';
  const { found, pending } = linking;
  if (!open) return <Button variant="link" size="sm" className="min-h-11 px-0" onClick={() => setOpen(true)}>Link a {word}</Button>;
  return (
    <div className="mt-2 grid max-w-md gap-2">
      <SearchField search="" onSearch={text => { if (text) linking.onFind(text); }} label={`Find a ${word} to link`} />
      {found ? (
        <>
          {found.rows.length ? (
            <ul className="m-0 grid list-none gap-1 p-0" aria-label="Found">
              {found.rows.map(row => (
                <li key={row.id} className="flex items-center justify-between gap-3">
                  <span className="min-w-0 wrap-anywhere">{row.name}</span>
                  <Button variant="outline" size="sm" className="shrink-0 [@media(max-width:760px)]:min-h-11" disabled={pending} aria-label={`Link ${row.name}`} onClick={() => linking.onLink(row.id)}>Link</Button>
                </li>
              ))}
            </ul>
          ) : <p className="v2-quiet m-0" role="status">Nobody new found for “{found.text}”.</p>}
          {found.more ? <p className="v2-quiet m-0">There are more. Type more of the name.</p> : null}
          {linking.onCreate ? <Button variant="link" size="sm" className="min-h-11 w-fit px-0" disabled={pending} onClick={() => linking.onCreate!(found.text)}>Add “{found.text}” as a new {word}</Button> : null}
        </>
      ) : null}
      <Button variant="ghost" size="sm" className="w-fit [@media(max-width:760px)]:min-h-11" disabled={pending} onClick={() => setOpen(false)}>Close</Button>
    </div>
  );
}

function RecordName({ name, rename }: { name: string; rename?: PeopleBookProps['rename'] }) {
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  if (!rename) return <h2>{name}</h2>;
  if (draft === null) return (
    <div className="flex flex-wrap items-center gap-x-3">
      <h2>{name}</h2>
      <Button variant="link" size="sm" className="min-h-11 px-0" onClick={() => setDraft(name)}>Edit name</Button>
    </div>
  );
  const next = draft.trim();
  return (
    <form className="flex flex-wrap items-center gap-2" onSubmit={(event) => {
      event.preventDefault();
      if (next === name) return setDraft(null);
      if (next) void rename.onRename(next).then(saved => { if (saved) setDraft(null); });
    }}>
      <h2 className="sr-only">{name}</h2>
      <Input autoFocus aria-label="Name" value={draft} maxLength={255} autoComplete="off" className="max-w-sm" aria-describedby={rename.message ? id : undefined} onChange={(event) => setDraft(event.target.value)} />
      <Button type="submit" disabled={!next || rename.pending}>{rename.pending ? 'Saving…' : 'Save'}</Button>
      <Button type="button" variant="ghost" disabled={rename.pending} onClick={() => setDraft(null)}>Cancel</Button>
      {rename.message ? <p id={id} role="alert" className="m-0 basis-full">{rename.message}</p> : null}
    </form>
  );
}

function PersonPage({ person, kind, linking, rename, remove, channels, notes, recentMail, onOpenConversation, onOpenDeal, onOpenRelated, onMoreRelated, onReviewDuplicate, mergeReview, onMerge, onSwapMerge, onCloseMerge, onUndoMerge }: PeopleBookProps & { person: PersonDetail }) {
  const labels = useV2Labels();
  const findMail = useRef<HTMLButtonElement>(null);
  const turn = usePageTurn(person.related?.items ?? [], person.related?.hasMore, person.related?.moreState);
  return (
    <div className="v2-record">
      <header className="v2-record-head">
        <Monogram initials={initialsOf(person.name)} />
        <div>
          <RecordName key={person.id} name={person.name} rename={rename} />
          {person.line ? <p className="v2-record-line">{person.line}</p> : null}
        </div>
      </header>

      {mergeReview ? <MergeReview review={mergeReview} onMerge={onMerge} onSwapMerge={onSwapMerge} onCloseMerge={onCloseMerge} /> : null}

      {person.merges?.length ? (
        <section className="v2-block" aria-label="Merges">
          <h3>Merged into this person</h3>
          <ol className="v2-history">
            {person.merges.map((merge) => (
              <li key={merge.id}>
                <span className="v2-history-main">
                  <span>{merge.text}</span>
                  {merge.undo === 'undone' ? <span className="v2-quiet">Undone</span> : null}
                  {typeof merge.undo === 'object' ? <span className="v2-quiet">Cannot undo: {merge.undo.blocked}</span> : null}
                </span>
                <span className="v2-history-side">
                  <time>{merge.when}</time>
                  {merge.undo === 'ready' && onUndoMerge ? (
                    <Button variant="ghost" size="sm" aria-label={`Undo: ${merge.text}`} onClick={() => onUndoMerge(merge.id)}>Undo</Button>
                  ) : null}
                </span>
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      {person.fields.length > 0 ? (
        <dl className="v2-fields">
          {person.fields.map((field) => (
            <div key={field.label}>
              <dt>{field.label}</dt>
              <dd>{field.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      {channels && <ContactChannels channels={channels} />}

      {notes ? <Notes notes={notes} at={person.id} /> : null}

      {person.duplicates?.length && !mergeReview ? (
        <section className="v2-block" aria-label="Possible duplicates">
          <h3>Possible duplicates</h3>
          <ul className="v2-lines">
            {person.duplicates.map((other) => (
              <li key={other.id} className="v2-duplicate">
                <span className="v2-line-main">{other.name}</span>
                <span className="v2-quiet">{other.shared}</span>
                {onReviewDuplicate ? <Button variant="outline" size="sm" aria-label={`Review ${other.name}`} onClick={() => onReviewDuplicate(other.id)}>Review…</Button> : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {person.related ? (
        <section className="v2-block" aria-label={kind === 'company' ? 'Linked people' : person.related.title}>
          <h3>{person.related.title}</h3>
          {person.related.items.length === 0 ? <p className="v2-quiet">None yet.</p> : (
            <ul className="v2-lines">
              {person.related.items.map((item) => (
                <li key={item.id} className={linking ? 'v2-linked' : undefined}>
                  <LineButton ref={item.id === turn.targetId ? turn.target : undefined} onClick={onOpenRelated && (() => onOpenRelated(item.id))}>
                    <span className="v2-line-main">{item.name}</span>
                  </LineButton>
                  {linking ? <Button variant="link" size="sm" disabled={linking.pending} aria-label={`Unlink ${item.name}`} onClick={() => linking.onUnlink(item.id)}>Unlink</Button> : null}
                </li>
              ))}
            </ul>
          )}
          {person.related.hasMore && onMoreRelated ? (
            <MoreButton pending={person.related.moreState === 'loading'} onClick={() => turn.load(onMoreRelated)}>
              {person.related.moreState === 'failed' ? 'Retry more ' + person.related.title.toLowerCase() : 'Show more'}
            </MoreButton>
          ) : null}
          {linking?.unlinked ? (
            <div className="v2-undo" role="status">
              <span>Unlinked: {linking.unlinked.name}</span>
              <Button variant="outline" size="sm" disabled={linking.pending} onClick={linking.unlinked.onUndo}>Undo</Button>
            </div>
          ) : null}
          {linking?.message ? <p role="alert" className="m-0">{linking.message}</p> : null}
          {linking ? <LinkRecord key={person.id} linking={linking} company={kind !== 'company'} /> : null}
        </section>
      ) : null}

      {recentMail || person.conversations ? <section className="v2-block" aria-label="Conversations">
        <h3>Conversations</h3>
        {recentMail && <span className="sr-only" role="status">
          {recentMail.state === 'loading' ? 'Checking mail…' : recentMail.state === 'ready' && person.conversations?.length
            ? `Found ${person.conversations.length} ${person.conversations.length === 1 ? 'conversation' : 'conversations'}.` : null}
        </span>}
        {recentMail?.state === 'denied' && <p role="status">Inbox access is unavailable.</p>}
        {recentMail?.state === 'failed' && <p role="status">Could not check recent mail.</p>}
        {recentMail?.load && (
          <div className="flex flex-wrap gap-2">
            <Button ref={findMail} variant="outline" size="sm" className="min-h-11"
              aria-label={recentMail.state === 'ready' ? 'Reload conversations' : undefined}
              aria-disabled={recentMail.state === 'loading'} onClick={recentMail.state === 'loading' ? undefined : recentMail.load}>
              {recentMail.state === 'loading' ? 'Checking mail…' : recentMail.state === 'idle' ? 'Find conversations'
                : recentMail.state === 'ready' ? 'Reload' : 'Check again'}
            </Button>
            {recentMail.hide && (recentMail.state === 'ready' || recentMail.state === 'loading') &&
              <Button variant="ghost" size="sm" className="min-h-11"
                aria-label={recentMail.state === 'ready' ? 'Hide conversations' : 'Cancel lookup'}
                onClick={() => {
                  recentMail.hide?.();
                  findMail.current?.focus();
                }}>
                {recentMail.state === 'loading' ? 'Cancel' : 'Hide'}
              </Button>}
          </div>
        )}
        {recentMail?.state === 'ready' && (
          <p className="v2-quiet v2-small">
            {recentMail.latest && <>Newest saved message · <time dateTime={recentMail.latest.iso}>{recentMail.latest.label}</time><br /></>}
            {recentMail.truncated ? 'Only the most recent saved conversations were checked.' : 'This list shows mail saved in CRM.'}
            {' '}New messages may be missing.
          </p>
        )}
        {recentMail && recentMail.state !== 'ready' ? null : !person.conversations?.length ? (
          <p role="status" className="v2-quiet">{!recentMail ? 'No conversations yet.'
            : recentMail.truncated ? 'No match in the loaded conversations.' : 'No saved conversations for this contact.'}</p>
        ) : (
          <ul className="v2-lines">
            {person.conversations.map((item) => (
              <li key={item.id}>
                <LineButton onClick={onOpenConversation && (() => onOpenConversation(item.id))}>
                  <span className="v2-line-main">
                    <ConversationLabel {...item} />
                  </span>
                  {item.status ? <span className="v2-status-inline"><span aria-hidden className="v2-dot" />{labels.queues[item.status]}</span> : null}
                  {!item.stamp && <time>{item.time}</time>}
                </LineButton>
              </li>
            ))}
          </ul>
        )}
      </section> : null}

      {person.deals ? <section className="v2-block" aria-label={labels.terms.deals}>
        <h3>{labels.terms.deals}</h3>
        {person.deals.length === 0 ? <p className="v2-quiet">No {labels.terms.deals.toLowerCase()}.</p> : (
          <ul className="v2-lines">
            {person.deals.map((deal) => (
              <li key={deal.id}>
                <LineButton onClick={onOpenDeal && (() => onOpenDeal(deal.id))}>
                  <span className="v2-line-main">{deal.name}</span>
                  <span className="v2-status-inline"><span aria-hidden className="v2-dot" />{deal.stage}</span>
                </LineButton>
              </li>
            ))}
          </ul>
        )}
      </section> : null}

      {remove ? (
        <section className="v2-block" aria-label="Remove">
          <Button variant="outline" size="sm" className="min-h-11 text-destructive" disabled={remove.state === 'removing' || remove.state === 'in-deal' || remove.state === 'marked'} onClick={remove.onRemove}>
            {remove.state === 'removing' ? 'Removing…' : kind === 'company' ? 'Remove company' : `Remove from ${labels.sections.people}`}
          </Button>
          <p className="v2-quiet v2-small" role={remove.state ? 'status' : undefined}>
            {remove.state === 'in-deal' ? 'This person is in an open deal, so they stay.'
              : remove.state === 'marked' ? 'This person asked not to be contacted. The card stays as a reminder.'
              : remove.state === 'failed' ? 'Not removed. Try again.'
              : 'Mail, history and links are kept. You can undo this.'}
          </p>
        </section>
      ) : null}
    </div>
  );
}
