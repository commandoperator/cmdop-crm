import { useId, useState } from 'react';
import { Button, Input, Label } from '@djangocfg/ui-core/components';

export type ContactChannelState =
  | { state: 'idle' | 'loading' | 'failed'; load: () => void; hide: () => void }
  | { state: 'ready'; items: readonly { id?: string; kind: 'email' | 'phone'; value: string; resolved: boolean }[]; /** The person asked not to be contacted. */ doNotContact?: boolean; hide: () => void;
      /** The viewer may add and take off addresses. Absent: read only. */
      edit?: ChannelEdit };

export type ChannelEdit = Readonly<{
  pending?: boolean;
  /** Why the last change was not saved, host text. */
  message?: string;
  /** Resolves true when it is saved, so the field empties. */
  onAdd: (value: string) => Promise<boolean>;
  onRemove: (id: string) => void;
  /** "Do not contact" by hand. `onMark(false)` only where the mark is the viewer's own. */
  mark?: Readonly<{ mayTakeBack: boolean; onMark: (blocked: boolean) => void }>;
  /** The address just taken off. */
  removed?: Readonly<{ value: string; onUndo: () => void }>;
}>;

export function ContactChannels({ channels, compact = false }: { channels: ContactChannelState; compact?: boolean }) {
  const ready = channels.state === 'ready';
  const pending = channels.state === 'loading';
  const edit = channels.state === 'ready' && !compact ? channels.edit : undefined;
  const counts = { email: 0, phone: 0 };
  return (
    <section className={compact ? 'w-full min-w-0 basis-full' : 'v2-block'} aria-label="Email and phone">
      <Button variant={compact ? 'link' : 'outline'} size="sm" className={compact ? 'min-h-11 px-0' : 'min-h-11'} aria-expanded={ready}
        onClick={channels.state === 'ready' || channels.state === 'loading' ? channels.hide : channels.load}>
        {ready ? 'Hide email and phone' : pending ? 'Cancel contact lookup' :
          channels.state === 'failed' ? 'Retry email and phone' : 'Show email and phone'}
      </Button>
      {pending && <p role="status">Checking contact details…</p>}
      {channels.state === 'failed' && <p role="status">Could not load contact details.</p>}
      {ready && channels.doNotContact && (
        <div className="flex flex-wrap items-center gap-x-3">
          <p className="m-0 font-medium" role="status">Asked not to be contacted</p>
          {edit?.mark?.mayTakeBack ? <Button variant="link" size="sm" className="min-h-11 px-0" disabled={edit.pending} onClick={() => edit.mark!.onMark(false)}>May be contacted again</Button> : null}
        </div>
      )}
      {ready && (channels.items.length === 0
        ? <p role="status" className="v2-quiet">No saved email or phone.</p>
        : <dl className={compact ? 'v2-fields v2-sender-details' : 'v2-fields'}>
          {channels.items.map(({ id, kind, value, resolved }) => {
            const number = ++counts[kind];
            const label = kind === 'email' ? 'Email' : 'Phone';
            return (
              <div key={id ?? kind + number}>
                <dt>{label}{number > 1 ? ' ' + number : ''}</dt>
                <dd><bdi dir="ltr">{value}</bdi>
                  {kind === 'phone' && !resolved && <div className="v2-quiet">International format unconfirmed</div>}
                  {edit && id ? <Button variant="link" size="sm" className="ml-2 h-auto px-0 py-0 [@media(max-width:760px)]:min-h-11" disabled={edit.pending} aria-label={`Remove ${value}`} onClick={() => edit.onRemove(id)}>Remove</Button> : null}
                </dd>
              </div>
            );
          })}
        </dl>)}
      {edit?.removed ? (
        <div className="v2-undo" role="status">
          <span>Removed: <bdi dir="ltr">{edit.removed.value}</bdi></span>
          <Button variant="outline" size="sm" disabled={edit.pending} onClick={edit.removed.onUndo}>Undo</Button>
        </div>
      ) : null}
      {edit ? <AddChannel edit={edit} /> : null}
      {edit?.mark && ready && !channels.doNotContact ? (
        <div className="mt-2">
          <Button variant="link" size="sm" className="min-h-11 px-0" disabled={edit.pending} onClick={() => edit.mark!.onMark(true)}>Mark “do not contact”</Button>
          <p className="v2-quiet v2-small m-0">Holds in every project of this company. You can take it back.</p>
        </div>
      ) : null}
    </section>
  );
}

function AddChannel({ edit }: { edit: ChannelEdit }) {
  const id = useId();
  const [value, setValue] = useState('');
  return (
    <form className="mt-2 flex max-w-md flex-wrap items-end gap-2" onSubmit={(event) => {
      event.preventDefault();
      if (value.trim()) void edit.onAdd(value.trim()).then(saved => { if (saved) setValue(''); });
    }}>
      <div className="min-w-0 flex-1">
        <Label htmlFor={id}>Add an email or a phone</Label>
        <Input id={id} value={value} autoComplete="off" maxLength={320} aria-describedby={edit.message ? id + '-note' : undefined} onChange={(event) => setValue(event.target.value)} />
      </div>
      <Button type="submit" variant="outline" disabled={edit.pending || !value.trim()}>{edit.pending ? 'Saving…' : 'Add'}</Button>
      {edit.message ? <p id={id + '-note'} role="alert" className="m-0 basis-full">{edit.message}</p> : null}
    </form>
  );
}
