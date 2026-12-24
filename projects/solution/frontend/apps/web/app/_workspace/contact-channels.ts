import { useLayoutEffect, useRef, useState } from 'react';
import type { PeopleBookProps } from '@reforms-crm/ui';
import { crmDirectoryChannelAdd, crmDirectoryChannelRetire, crmDirectoryChannels, crmDirectoryContactMark } from '../_lib/api/generated/endpoints/crm/crm';

type Selection = { id: string };
type Channels = NonNullable<PeopleBookProps['channels']>;
type Ready = Extract<Channels, { state: 'ready' }>;
type Page = Awaited<ReturnType<typeof crmDirectoryChannels>>;
type Result = { selection: Selection } & ({ state: 'loading' | 'failed' } | { state: 'ready'; page: Page });
type Change = { selection: Selection; pending: boolean; message?: string; removed?: string };
const write = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;

// A card visit owns the result. Hide, leaving the card and grant rechecks all
// discard it. Do not cache contact values in the directory or the mail list.
export function useContactChannels(tenant: string, project: string, selection: Selection | null,
  refuse: (record: string | null) => void, editable = false): PeopleBookProps['channels'] {
  const [result, setResult] = useState<Result | null>(null);
  const [change, setChange] = useState<Change | null>(null);
  const pending = useRef<AbortController | null>(null);
  const shown = useRef(selection);
  shown.current = selection;
  useLayoutEffect(() => {
    setResult(null);
    setChange(null);
    return () => {
      pending.current?.abort();
      pending.current = null;
    };
  }, [selection]);

  function hide() {
    pending.current?.abort();
    pending.current = null;
    setResult(null);
    setChange(null);
  }

  async function load() {
    if (!selection || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setResult({ selection, state: 'loading' });
    try {
      // Django checks the directory grant and the contact's active project link together.
      const page = await crmDirectoryChannels(tenant, project, selection.id, {
        signal: request.signal, validation: 'strict', expectedStatus: 200, cache: 'no-store',
      });
      if (request.signal.aborted) return;
      if (page.contactId !== selection.id) return refuse(selection.id);
      setResult({ selection, state: 'ready', page });
    } catch (error) {
      if (request.signal.aborted) return;
      if (error instanceof Error && error.name === 'APIError' && 'statusCode' in error) {
        if (error.statusCode === 401) return refuse(null);
        if (error.statusCode === 403) return refuse(selection.id);
      }
      setResult({ selection, state: 'failed' });
    } finally {
      if (pending.current === request) pending.current = null;
    }
  }

  const current = result?.selection === selection ? result : null;

  /** Django answers with the whole current list. A late answer never lands on another card. */
  async function save(command: (id: string) => Promise<Page>, removed?: string): Promise<boolean> {
    const visit = selection;
    if (!visit || change?.pending) return false;
    setChange({ selection: visit, pending: true });
    try {
      const page = await command(visit.id);
      if (shown.current !== visit) return true;
      if (page.contactId !== visit.id) { refuse(visit.id); return false; }
      setResult({ selection: visit, state: 'ready', page });
      setChange(removed ? { selection: visit, pending: false, removed } : null);
      return true;
    } catch (error) {
      if (shown.current !== visit) return false;
      const code = error instanceof Error && error.name === 'APIError' && 'statusCode' in error ? error.statusCode : 0;
      if (code === 401 || code === 403) { refuse(code === 401 ? null : visit.id); return false; }
      setChange({ selection: visit, pending: false, message: code === 400 ? 'This is not an address or a phone number we can read.'
        : code === 409 ? 'It is already on this card, or the card changed. Look at it again.' : 'We do not know if it was saved. Hide and show the list to check.' });
      return false;
    }
  }
  const add = (value: string) => save(id => crmDirectoryChannelAdd(tenant, project, id,
    { commandId: crypto.randomUUID(), kind: value.includes('@') ? 'email' : 'phone', value }, write));
  function remove(channelId: string) {
    const item = current?.state === 'ready' ? current.page.items.find(row => row.id === channelId) : undefined;
    if (item) void save(id => crmDirectoryChannelRetire(tenant, project, id, channelId,
      { commandId: crypto.randomUUID(), expectedRevision: item.revision }, write), item.value);
  }

  if (!selection) return;
  const mine = change?.selection === selection ? change : null;
  const removed = mine?.removed;
  return current?.state === 'ready' ? {
      state: 'ready', items: current.page.items, doNotContact: current.page.doNotContact, hide,
      edit: editable && current.page.mayChange ? { pending: mine?.pending, message: mine?.message, onAdd: add, onRemove: remove,
        mark: { mayTakeBack: current.page.mayContactAgain, onMark: blocked => void save(id => crmDirectoryContactMark(tenant, project, id, { commandId: crypto.randomUUID(), blocked }, write)) },
        removed: removed ? { value: removed, onUndo: () => void add(removed) } : undefined } : undefined,
    }
    : { state: current?.state ?? 'idle', load, hide };
}
