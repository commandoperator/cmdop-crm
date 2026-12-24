import { useEffect, useRef, useState } from 'react';
import type { DirectoryKind, PeopleBookProps } from '@reforms-crm/ui';
import { crmDirectoryAffiliationSet, crmDirectoryCreate, crmDirectorySearch } from '../_lib/api/generated/endpoints/crm/crm';
import { checkDirectoryPage } from './directory-page';

type Linked = { id: string; name: string; relationVersion: number };
type Found = NonNullable<NonNullable<PeopleBookProps['linking']>['found']>;
type State = { at: string; pending?: boolean; message?: string; found?: Found; unlinked?: Linked };
const write = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const code = (error: unknown) => error instanceof Error && error.name === 'APIError' && 'statusCode' in error ? error.statusCode : 0;

/** Links between a person and a company, from either card. `changed` reads the card's links again. */
export function useRecordLinks(tenant: string, project: string, kind: DirectoryKind, id: string | null, linked: readonly Linked[],
  may: { link: boolean; create: boolean }, changed: () => void, refuse: (id: string | null) => void): PeopleBookProps['linking'] {
  const [state, setState] = useState<State | null>(null);
  const shown = useRef(id);
  shown.current = id;
  useEffect(() => setState(null), [id]);
  if (!id || !may.link) return;
  const at = id, other: DirectoryKind = kind === 'contact' ? 'company' : 'contact';
  const mine = state?.at === at ? state : null;

  async function act(work: () => Promise<Partial<State>>, conflict = 'This link changed. Look at it again.') {
    if (mine?.pending) return;
    setState({ ...mine, at, pending: true, message: undefined });
    try {
      const next = await work();
      if (shown.current === at) setState({ at, ...next });
    } catch (error) {
      if (shown.current !== at) return;
      if (code(error) === 401 || code(error) === 403) return refuse(code(error) === 401 ? null : at);
      setState({ ...mine, at, pending: false, message: code(error) === 409 ? conflict : code(error) === 400 ? 'They are already linked, or this name cannot be saved.'
        : 'We do not know if it was saved. Open the card again.' });
      if (code(error) === 409) changed();
    }
  }
  async function set(otherId: string, active: boolean, expectedVersion: number) {
    const [contact, company] = kind === 'contact' ? [at, otherId] : [otherId, at];
    const done = await crmDirectoryAffiliationSet(tenant, project, contact, company, { commandId: crypto.randomUUID(), active, expectedVersion }, write);
    if (done.contactId !== contact || done.companyId !== company || done.active !== active) throw new Error('Another link was answered');
    changed();
  }
  const unlinked = mine?.unlinked;
  return {
    pending: mine?.pending, message: mine?.message, found: mine?.found,
    onFind: text => void act(async () => {
      const page = await crmDirectorySearch(tenant, project, other, { search: text, after: null }, write);
      checkDirectoryPage(page, other);
      return { found: { text, more: Boolean(page.nextCursor), rows: page.records.filter(row => !linked.some(x => x.id === row.id)).map(row => ({ id: row.id, name: row.name })) } };
    }),
    onLink: otherId => void act(async () => { await set(otherId, true, 0); return {}; }),
    onCreate: may.create ? name => void act(async () => {
      const made = await crmDirectoryCreate(tenant, project, other, { commandId: crypto.randomUUID(), name }, write);
      await set(made.id, true, 0);
      return {};
    }) : undefined,
    onUnlink: otherId => {
      const row = linked.find(x => x.id === otherId);
      if (row) void act(async () => { await set(otherId, false, row.relationVersion); return { unlinked: row }; });
    },
    unlinked: unlinked ? { name: unlinked.name, onUndo: () => void act(async () => { await set(unlinked.id, true, 0); return {}; }) } : undefined,
  };
}
