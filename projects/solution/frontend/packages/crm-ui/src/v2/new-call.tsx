import { useId, type FormEvent } from 'react';
import { Button, Dialog, DialogContent, DialogDescription, DialogTitle, Input } from '@djangocfg/ui-core/components';

export type NewCallPerson = Readonly<{ id: string; name: string }>;
export type NewCallPeople = Readonly<{ state: 'ready'; rows: readonly NewCallPerson[] }> | Readonly<{ state: 'loading' | 'unavailable' }>;

/**
 * Start a call: who it is with, and a title if one is wanted. The link is that person's own: one seat, no form to fill in.
 * The host searches People and makes the link; this only shows what it was given.
 */
export function NewCallDialog({ title, search, people, chosen, pending, problem, onTitle, onSearch, onChoose, onCancel, onStart }: Readonly<{
  title: string; search: string; people: NewCallPeople; chosen: NewCallPerson | null; pending?: boolean; problem?: string;
  onTitle: (title: string) => void; onSearch: (search: string) => void; onChoose: (person: NewCallPerson) => void; onCancel: () => void; onStart: () => void;
}>) {
  const id = useId();
  const submit = (event: FormEvent) => { event.preventDefault(); if (chosen && !pending) onStart(); };
  // The one chosen stays in sight while another word is typed.
  const rows = people.state === 'ready' ? [...(chosen && !people.rows.some((row) => row.id === chosen.id) ? [chosen] : []), ...people.rows] : chosen ? [chosen] : [];
  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel(); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogTitle>New call</DialogTitle>
        <DialogDescription>You get a link to send. Nobody is written to from here.</DialogDescription>
        <form className="grid min-w-0 gap-5" onSubmit={submit}>
          <div className="grid min-w-0 gap-2">
            <label htmlFor={`${id}-search`} className="text-sm font-medium">Who is it with?</label>
            <Input id={`${id}-search`} type="search" maxLength={255} placeholder="Search People" value={search} onChange={(event) => onSearch(event.target.value)} />
            <fieldset className="grid max-h-56 min-w-0 gap-1 overflow-y-auto" aria-busy={people.state === 'loading' || undefined}>
              <legend className="sr-only">People</legend>
              {rows.map((person) => (
                <label key={person.id} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm has-checked:bg-muted has-focus-visible:ring-2 has-focus-visible:ring-ring">
                  <input className="size-4 shrink-0 accent-primary" type="radio" name={`${id}-person`} checked={chosen?.id === person.id} onChange={() => onChoose(person)} />
                  <span className="min-w-0 truncate">{person.name}</span>
                </label>
              ))}
              {people.state === 'loading' ? <p role="status" className="px-3 py-2 text-sm text-muted-foreground">Looking in People…</p> : null}
              {people.state === 'unavailable' ? <p role="status" className="px-3 py-2 text-sm text-muted-foreground">People cannot be read right now.</p> : null}
              {people.state === 'ready' && rows.length === 0 ? <p role="status" className="px-3 py-2 text-sm text-muted-foreground">Nobody by that name.</p> : null}
            </fieldset>
          </div>
          <label className="grid gap-2 text-sm font-medium">
            Title (optional)
            <Input maxLength={200} value={title} onChange={(event) => onTitle(event.target.value)} />
          </label>
          {problem ? <p role="alert" className="text-sm text-destructive">{problem}</p> : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" onClick={onCancel}>Cancel</Button>
            <Button type="submit" disabled={!chosen || pending}>{pending ? 'Making the link…' : 'Make the link'}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
