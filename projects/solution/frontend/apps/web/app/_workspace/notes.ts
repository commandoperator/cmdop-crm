import { useCallback, useEffect, useRef, useState } from 'react';
import type { NotesState } from '@reforms-crm/ui';
import { crmNoteAdd, crmNotePresence, crmNotes } from '../_lib/api/generated/endpoints/crm/crm';
import type { Notes } from '../_lib/api/generated/models/notes.zod';

type Kind = Notes['kind'];
type Shown = { at: string } & ({ state: 'loading' | 'failed' | 'refused' } | { state: 'ready'; page: Notes });
type Change = { at: string; pending: boolean; message?: string; removed?: string };
const strict = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const statusOf = (error: unknown) => (error instanceof Error && 'statusCode' in error ? error.statusCode : null);
const day = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

/** The notes beside the record on the page. Kept only while it is open; a late answer never lands on another record. */
export function useNotes(tenant: string, project: string, kind: Kind, record: string | null): NotesState | undefined {
  const at = record && [tenant, project, kind, record].join('/');
  const [shown, setShown] = useState<Shown | null>(null);
  const [change, setChange] = useState<Change | null>(null);
  const [attempt, setAttempt] = useState(0);
  const open = useRef(at);
  open.current = at;
  // The same words sent twice after an unknown outcome are one note.
  const command = useRef<{ key: string; id: string } | null>(null);

  useEffect(() => {
    setChange(null);
    if (!record || !at) { setShown(null); return; }
    const active = new AbortController();
    setShown({ at, state: 'loading' });
    crmNotes(tenant, project, kind, record, { ...strict, signal: active.signal }).then(page => {
      if (!active.signal.aborted) setShown({ at, state: 'ready', page });
    }).catch(error => {
      if (active.signal.aborted) return;
      const code = statusOf(error);
      setShown({ at, state: code === 401 || code === 403 || code === 404 ? 'refused' : 'failed' });
    });
    return () => active.abort();
  }, [tenant, project, kind, record, at, attempt]);

  const save = useCallback(async (send: () => Promise<Notes>, removed?: string) => {
    if (!at) return false;
    setChange({ at, pending: true });
    try {
      const page = await send();
      if (open.current !== at) return true;
      setShown({ at, state: 'ready', page });
      setChange(removed ? { at, pending: false, removed } : null);
      return true;
    } catch (error) {
      if (open.current !== at) return false;
      const code = statusOf(error);
      setChange({ at, pending: false, message: code === 403 || code === 401 ? 'You may not write here.' : code === 400 ? 'This note cannot be saved.'
        : 'We do not know if it was saved. Send it again: it will not be there twice.' });
      return false;
    }
  }, [at]);

  if (!record || !at || shown?.at !== at || shown.state === 'refused') return undefined;
  if (shown.state === 'loading') return { state: 'loading' };
  if (shown.state !== 'ready') return { state: 'failed', load: () => setAttempt(n => n + 1) };
  const mine = change?.at === at ? change : null;
  const present = (id: string, back: boolean) => save(() => crmNotePresence(tenant, project, kind, record, id, { present: back }, strict), back ? undefined : id);
  const { items, truncated, mayChange } = shown.page;
  return {
    state: 'ready', truncated,
    items: items.map(note => ({ id: note.id, text: note.text, by: [note.mine ? 'You' : note.author, day.format(new Date(note.createdAt))].filter(Boolean).join(' · ') })),
    edit: mayChange ? {
      pending: mine?.pending, message: mine?.message,
      onAdd: text => {
        const key = JSON.stringify([at, text]);
        if (command.current?.key !== key) command.current = { key, id: crypto.randomUUID() };
        const commandId = command.current.id;
        return save(() => crmNoteAdd(tenant, project, kind, record, { commandId, text }, strict)).then(saved => {
          if (saved) command.current = null;
          return saved;
        });
      },
      onRemove: id => void present(id, false),
      removed: mine?.removed ? { onUndo: () => void present(mine.removed!, true) } : undefined,
    } : undefined,
  };
}
