import { useId, useState } from 'react';
import { Button, Label, Textarea } from '@djangocfg/ui-core/components';

export type NotesState =
  | Readonly<{ state: 'loading' }>
  | Readonly<{ state: 'failed'; load: () => void }>
  | Readonly<{
      state: 'ready';
      /** Newest first. `by` is host text: the writer and the day, e.g. "You · 15 Dec". */
      items: readonly Readonly<{ id: string; text: string; by: string }>[];
      /** There are older ones than the list shows. */
      truncated?: boolean;
      /** The viewer may write here. Absent: read only. */
      edit?: Readonly<{
        pending?: boolean;
        /** Why the last change was not saved, host text. */
        message?: string;
        /** Resolves true when it is saved, so the field empties. */
        onAdd: (text: string) => Promise<boolean>;
        onRemove: (id: string) => void;
        /** The note just taken off. */
        removed?: Readonly<{ onUndo: () => void }>;
      }>;
    }>;

const LIMIT = 4000;

/** A person's own words beside a record. Not edited: taken off and written anew. `at` names the record, so a draft never moves to another. */
export function Notes({ notes, at }: { notes: NotesState; at: string }) {
  const id = useId();
  const [draft, setDraft] = useState({ at, text: '' });
  const text = draft.at === at ? draft.text : '';
  const edit = notes.state === 'ready' ? notes.edit : undefined;
  return (
    <section className="v2-block" aria-label="Notes">
      <h3>Notes</h3>
      {notes.state === 'loading' ? <p role="status" className="v2-quiet">Loading notes…</p> : null}
      {notes.state === 'failed' ? (
        <p role="status" className="v2-quiet">Notes are unavailable right now. <Button variant="link" size="sm" className="h-auto px-0" onClick={notes.load}>Try again</Button></p>
      ) : null}
      {notes.state === 'ready' ? (
        <>
          {edit ? (
            <form className="v2-note-form" onSubmit={(event) => {
              event.preventDefault();
              if (text.trim()) void edit.onAdd(text.trim()).then((saved) => { if (saved) setDraft((now) => (now.at === at ? { at, text: '' } : now)); });
            }}>
              <Label htmlFor={id} className="sr-only">Add a note</Label>
              <Textarea id={id} rows={2} value={text} maxLength={LIMIT} disabled={edit.pending} placeholder="What to remember: called, asked to ring in March"
                aria-describedby={edit.message ? `${id}-why` : undefined} onChange={(event) => setDraft({ at, text: event.target.value })} />
              {edit.message ? <p id={`${id}-why`} role="alert" className="m-0">{edit.message}</p> : null}
              <div className="v2-move-actions"><Button type="submit" variant="outline" disabled={edit.pending || !text.trim()}>{edit.pending ? 'Saving…' : 'Add note'}</Button></div>
            </form>
          ) : null}
          {edit?.removed ? (
            <div className="v2-undo" role="status">
              <span>Note removed</span>
              <Button variant="outline" size="sm" disabled={edit.pending} onClick={edit.removed.onUndo}>Undo</Button>
            </div>
          ) : null}
          {notes.items.length === 0 ? (edit ? null : <p className="v2-quiet">No notes.</p>) : (
            <ul className="v2-notes">
              {notes.items.map((note) => (
                <li key={note.id}>
                  <p className="v2-message-body m-0">{note.text}</p>
                  <p className="v2-quiet m-0">{note.by}
                    {edit ? <Button variant="link" size="sm" className="ml-2 h-auto px-0 py-0 [@media(max-width:760px)]:min-h-11" disabled={edit.pending}
                      aria-label={`Remove the note: ${note.text.slice(0, 60)}`} onClick={() => edit.onRemove(note.id)}>Remove</Button> : null}
                  </p>
                </li>
              ))}
            </ul>
          )}
          {notes.truncated ? <p className="v2-quiet">Older notes are not shown.</p> : null}
        </>
      ) : null}
    </section>
  );
}
